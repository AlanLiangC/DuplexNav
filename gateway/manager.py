"""Single-process console supervisor. CLI campaigns are always read-only."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from fastapi import HTTPException

from contracts.messages import Command, Mode, RunSpec
from evaluation import runner
from gateway.access import Lease
from gateway.services import Health, required
from gateway.store import compact, current, list_roots, manifest
from memory.journal import load, save

ACTIVE = {"queued", "running"}


class Manager:
    def __init__(self, base: Path, gpus: list[int], health: Health):
        self.base = base
        self.gpus = gpus
        self.health = health
        self.leases: dict[Path, Lease] = {}
        self.processes: dict[Path, subprocess.Popen] = {}
        self.entries = {}
        self.start_lock = asyncio.Lock()
        self.write_locks = defaultdict(asyncio.Lock)
        self.tasks = set()
        self.audio = set()

    def restore(self):
        for root in list_roots(self.base):
            info = compact(root)
            if not info["managed"]:
                continue
            self.entries[manifest(root)["spec"]["request_id"]] = root
            if info["status"] in ACTIVE:
                self.leases[root] = Lease(needs_hold=info["mode"] == Mode.LAB)

    def owned(self, root, identity):
        return root in self.leases and self.leases[root].owned(identity)

    def touch(self, root, identity, *, takeover=False):
        lease = self.leases.get(root)
        return bool(lease and lease.claim(identity, takeover=takeover))

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def create(self, spec: RunSpec, identity):
        async with self.start_lock:
            prior = self.entries.get(spec.request_id)
            if prior:
                if manifest(prior)["spec"] != spec.model_dump(mode="json"):
                    raise HTTPException(409, "该请求编号已用于不同参数")
                return prior
            active = [
                compact(r) for r in self.leases if load(r / "status.json", {}).get("status") in ACTIVE
            ]
            if any(r["mode"] == spec.mode for r in active):
                raise HTTPException(409, "该模式已有运行中的实验，请在运行记录中打开")
            health = await self.health.check(refresh=True)
            missing = [k for k in required(spec) if not health["services"].get(k)]
            if missing:
                raise HTTPException(503, "服务未就绪 · " + " / ".join(missing))
            root = await asyncio.to_thread(runner.create_run, spec)
            (root / ".console").touch(mode=0o600)
            lease = self.leases[root] = Lease()
            lease.claim(identity, takeover=True)
            self.entries[spec.request_id] = root
            gpu_ids = self.gpus if spec.mode == Mode.EVAL else self.gpus[:1]
            cmd = [
                sys.executable,
                "-u",
                "-m",
                "evaluation.runner",
                "resume",
                str(root),
                "--gpus",
                ",".join(map(str, gpu_ids)),
            ]
            try:
                with (root / "console.log").open("ab") as fp:
                    proc = await asyncio.to_thread(
                        subprocess.Popen,
                        cmd,
                        cwd=runner.ROOT,
                        stdout=fp,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
            except OSError as exc:
                save(
                    root / "status.json", dict(status="failed", reason=str(exc)[:180], updated=runner.now())
                )
                raise HTTPException(500, "启动失败，查看 console.log") from exc
            self.processes[root] = proc
            self.spawn(self.supervise(root, proc))
            return root

    async def supervise(self, root, proc):
        while True:
            try:
                code = await asyncio.to_thread(proc.wait, timeout=1)
                break
            except subprocess.TimeoutExpired:
                continue
        if load(root / "status.json", {}).get("status") in ACTIVE:
            save(
                root / "status.json",
                dict(status="failed", reason=f"运行器异常退出 · {code}", updated=runner.now()),
            )
        self.processes.pop(root, None)
        self.leases.pop(root, None)

    def check(self, root, identity):
        if not self.owned(root, identity):
            raise HTTPException(403, "当前为只读观察，控制权由另一个窗口持有或已过期")
        if load(root / "status.json", {}).get("status") not in ACTIVE:
            raise HTTPException(409, "本次运行已经结束")

    def abort(self, root, identity):
        self.check(root, identity)
        (root / "abort").touch()

    async def enqueue(
        self, root: Path, command: Command, *, identity=None, source="text", received_ns=None
    ):
        stamp = received_ns or time.monotonic_ns()
        spec = manifest(root)["spec"]
        if spec["mode"] == Mode.EVAL or (command.kind == "point" and spec["mode"] != Mode.DEBUG):
            raise HTTPException(403, "该模式不允许此类控制")
        if spec["mode"] == Mode.DEBUG and command.kind not in {"hold", "resume", "end", "cancel", "point"}:
            raise HTTPException(403, "真值调试仅支持地图点选和运行控制")
        async with self.write_locks[root]:
            if identity is not None:
                self.check(root, identity)
            elif source != "lease":
                raise HTTPException(403, "缺少控制租约")
            number = spec["episode_ids"][0]
            directory, _ = current(root, number)
            state = load(directory / "state.json") if directory else None
            if not state:
                raise HTTPException(409, "等待执行器首帧")
            if state["state"] in {"ENDING", "ENDED", "FAILED", "STOPPING"}:
                raise HTTPException(409, "机器人已进入结束流程")
            if source == "lease" and state["state"] in {"HELD", "HOLD_PENDING", "IDLE"}:
                return {"accepted": False, "reason": "already_held"}
            if command.epoch is not None and command.epoch != state["epoch"]:
                raise HTTPException(409, "此命令来自上一局")
            wire = command.model_copy(update={"epoch": state["epoch"]}).model_dump(mode="json")
            result = await asyncio.to_thread(self.append, directory, wire, source, stamp)
            return result

    @staticmethod
    def append(directory, wire, source, stamp):
        # Serialized append and durable event IDs make a reconnect safe, even if
        # the browser missed the ACK. An existing ID can never change the intent.
        cmds = directory / "commands.jsonl"
        identity = wire["event_id"]
        if cmds.is_file():
            with cmds.open() as f:
                for line in f:
                    prev = json.loads(line)
                    if prev["command"]["event_id"] != identity:
                        continue
                    if prev["command"] != wire:
                        raise HTTPException(409, "该消息编号已用于其他命令")
                    if (directory / "events.jsonl").is_file():
                        from evaluation.reports import read_events

                        for e in read_events(directory / "events.jsonl"):
                            if (
                                e["kind"] in {"command.accepted", "command.rejected"}
                                and e["payload"]["event_id"] == identity
                            ):
                                return {"type": "receipt", "event": e}
                    return {"type": "queued", "event_id": identity, "received_ns": prev["received_ns"]}
        row = dict(command=wire, source=source, received_ns=stamp)
        with cmds.open("ab") as f:
            f.write((json.dumps(row, ensure_ascii=False) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())
        return {"type": "queued", "event_id": identity, "received_ns": stamp}

    async def watchdog(self):
        while True:
            for root, lease in list(self.leases.items()):
                if load(root / "status.json", {}).get("status") not in ACTIVE:
                    self.leases.pop(root, None)
                    continue
                lease.expire(interactive=manifest(root)["spec"]["mode"] == Mode.LAB)
                if lease.needs_hold:
                    try:
                        await self.enqueue(
                            root, Command(kind="hold", text="控制连接超时，自动暂停"), source="lease"
                        )
                    except HTTPException:
                        continue
                    lease.needs_hold = False
            await asyncio.sleep(0.5)

    async def close(self):
        for root in list(self.leases):
            if manifest(root)["spec"]["mode"] == Mode.LAB:
                try:
                    await self.enqueue(
                        root, Command(kind="hold", text="控制服务关闭，自动暂停"), source="lease"
                    )
                except HTTPException:
                    pass
        for root, proc in list(self.processes.items()):
            if load(root / "status.json", {}).get("status") not in ACTIVE:
                try:
                    await asyncio.to_thread(proc.wait, timeout=4)
                except subprocess.TimeoutExpired:
                    pass
        for task in tuple(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
