"""Ordered, resumable event feed. Live frames deliberately use a separate path."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import anyio
from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from contracts.messages import Command
from evaluation.runner import COMPLETE
from gateway.access import controller
from gateway.manager import Manager
from gateway.store import current, manifest, read_audio, read_since, resume_offset, snapshot
from memory.journal import load


async def together(*coroutines):
    tasks = [asyncio.create_task(c) for c in coroutines]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        # Finish the sibling tasks even if the ASGI server is already
        # cancelling the websocket scope after a client disconnect.
        with anyio.CancelScope(shield=True):
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def events(socket: WebSocket, manager: Manager, root: Path, user: str, authorize):
    await socket.accept()
    try:
        hello = await asyncio.wait_for(socket.receive_json(), 6)
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            await socket.close(4400)
            return
        identity = controller(user, str(hello.get("tab", "")))
        n = int(hello.get("number", 0)) or manifest(root)["spec"]["episode_ids"][0]
        seq = max(0, int(hello.get("last_event_seq", 0)))
        attempt = int(hello.get("attempt", 0))
        audio_offset = max(0, int(hello.get("audio_offset", 0)))
        current(root, n)
    except (TypeError, ValueError, TimeoutError, HTTPException, WebSocketDisconnect):
        await socket.close(4400)
        return

    gate = asyncio.Lock()

    async def send(msg):
        async with gate:
            await asyncio.wait_for(socket.send_json(msg), 8)

    async def receive():
        while True:
            raw = await asyncio.wait_for(socket.receive_text(), 23)
            now = time.monotonic_ns()
            if not authorize():
                await socket.close(4401)
                return
            try:
                if len(raw) > 5000:
                    raise HTTPException(413, "消息过长")
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    raise HTTPException(422, "消息格式错误")
                if msg.get("type") in {"heartbeat", "claim"}:
                    if msg["type"] == "claim":
                        if not manager.touch(root, identity, takeover=True):
                            raise HTTPException(403, "控制租约不可用")
                    else:
                        manager.touch(root, identity)
                    await send({"type": "heartbeat", "control": manager.owned(root, identity)})
                elif msg.get("type") == "command":
                    command = Command.model_validate(msg.get("command"))
                    manager.touch(root, identity)
                    receipt = await manager.enqueue(root, command, identity=identity, received_ns=now)
                    await send(receipt)
                else:
                    raise HTTPException(422, "不支持的消息类型")
            except HTTPException as exc:
                await send(dict(type="error", detail=exc.detail, status=exc.status_code))
            except (TypeError, ValueError, ValidationError):
                await send(dict(type="error", detail="命令无效，请检查类型和内容", status=422))

    async def publish():
        nonlocal seq, attempt, audio_offset
        offset = None
        previous = None
        last = 0
        while authorize():
            snap = await asyncio.to_thread(snapshot, root, n)
            directory, which = current(root, n)
            if directory:
                if which == attempt and offset is None:
                    offset = await asyncio.to_thread(resume_offset, directory / "events.jsonl", seq)
                if which != attempt or offset is None:
                    seq, offset, attempt, audio_offset = 0, 0, which, 0
                    await send(dict(type="reset", attempt=which))
                while True:
                    offset, batch = await asyncio.to_thread(
                        read_since, directory / "events.jsonl", offset, seq
                    )
                    if batch:
                        await send(dict(type="events", events=batch))
                        seq = batch[-1]["seq"]
                    if len(batch) < 250:
                        break
                if snap["has_audio"]:
                    file = directory / "audio-events.jsonl"
                    if file.is_file() and file.stat().st_size < audio_offset:
                        audio_offset = 0
                        await send(dict(type="audio.reset"))
                    while True:
                        audio_offset, batch = await asyncio.to_thread(read_audio, file, audio_offset)
                        if batch:
                            await send(dict(type="audio", events=batch, offset=audio_offset))
                        if len(batch) < 150:
                            break
            lease = manager.leases.get(root)
            control = bool(lease and lease.owned(identity))
            can_claim = bool(lease and not lease.holder)
            state = snap["state"] or {}
            signature = (
                seq,
                snap["frame_ms"],
                state.get("seq"),
                state.get("step_id"),
                snap["run"]["updated"],
                control,
                can_claim,
                snap["run"]["status"],
                snap["summary"] is not None,
            )
            if previous != signature or time.monotonic() - last > 2:
                await send(dict(type="snapshot", data=snap, control=control, can_claim=can_claim))
                previous, last = signature, time.monotonic()
            if snap["run"]["status"] in COMPLETE:
                await send({"type": "done"})
                return
            await asyncio.sleep(0.18)
        await socket.close(4401)

    try:
        await together(receive(), publish())
    except (TimeoutError, WebSocketDisconnect, OSError):
        return


async def frames(socket: WebSocket, root: Path, n: int, authorize):
    await socket.accept()
    mtime = 0
    try:
        while authorize() and load(root / "status.json", {}).get("status") == "running":
            path, _ = current(root, n)
            if path and (file := path / "latest.jpg").is_file():
                stamp = file.stat().st_mtime_ns
                if stamp > mtime:
                    data = await asyncio.to_thread(file.read_bytes)
                    await asyncio.wait_for(socket.send_bytes(data), 2)
                    mtime = stamp
            await asyncio.sleep(0.095)
    except (TimeoutError, WebSocketDisconnect, OSError):
        return
