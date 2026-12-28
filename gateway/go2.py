"""Authenticated, single-robot bridge. All session mutation runs on the ASGI loop."""

from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import math
import secrets
import subprocess
import time
from collections import deque
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from PIL import Image
from pydantic import Field

from adapters.go2.policy import FieldPolicy
from contracts.messages import Command, StrictModel
from gateway.access import COOKIE, controller, same_origin
from nav.lightnav import Frame

PROTOCOL = "go2.v1"
OPERATOR_TTL = 1.8
STALE_FRAME = 0.75
# Only join an older prediction near completion, never wait for a new one.
RESULT_GRACE = 0.035
Distance = Annotated[float, Field(ge=0, le=100)]


def checkout_revision():
    """Record the version at process startup, even if a later pull changes HEAD."""
    try:
        return subprocess.check_output(
            ["git", "describe", "--always", "--abbrev=12", "--match", "", "--dirty"],
            cwd=Path(__file__).resolve().parents[1],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


class Hello(StrictModel):
    protocol: Literal["go2.v1"]
    mode: Literal["shadow", "live", "replay"]
    interface: str = Field(min_length=1, max_length=32)
    camera: Literal["pinhole", "fisheye"]
    commit: str = Field(default="unknown", pattern=r"^(unknown|[0-9a-f]{12,64}(-dirty)?)$")


class Sensors(StrictModel):
    pose: tuple[float, float, float] | None = None
    speed: tuple[float, float, float] | None = None
    mode: int | None = None
    state_age: float | None = Field(default=None, ge=0)
    scan_age: float | None = Field(default=None, ge=0)
    ranges: list[Distance | None] = Field(default_factory=list, max_length=36)
    calibrated: bool = False
    frame_id: str = Field(default="", max_length=128)
    keys: int | None = Field(default=None, ge=0, le=65535)
    trip: str = Field(default="", max_length=40)
    block: str = Field(default="readonly", max_length=40)
    ack: int = Field(default=0, ge=0)
    receipt: Literal["idle", "preview", "queued", "sent", "expired", "halt", "error"] = "idle"
    output: tuple[float, float] = (0, 0)


class Sample(StrictModel):
    seq: int = Field(ge=1, le=2**40, strict=True)
    revision: int = Field(ge=0, strict=True)
    captured: float = Field(ge=0)
    telemetry: Sensors
    image: str = Field(min_length=4, max_length=340000)
    rtt: float | None = Field(default=None, ge=0)


class Action(StrictModel):
    op: Literal[
        "pair",
        "demo",
        "disconnect",
        "start",
        "hold",
        "resume",
        "end",
        "query",
        "monitor",
        "interrupt",
        "replace",
        "append",
    ]
    device: str = Field(default="", max_length=36)
    revision: int = Field(default=0, ge=0, strict=True)
    text: str = Field(default="", max_length=500)
    vision: bool = False
    confirm_live: bool = Field(default=False, strict=True)


class Watch(StrictModel):
    tab: str
    last: str = Field(max_length=100)
    visible: bool = Field(strict=True)


def decode(image):
    data = base64.b64decode(image, validate=True)
    with Image.open(io.BytesIO(data), formats=["JPEG"]) as im:
        if not 32 <= im.width <= 1920 or not 32 <= im.height <= 1080:
            raise ValueError("unexpected resolution")
        im.load()
        return data, im.size


class Hub:
    def __init__(self, runs: Path, policy=FieldPolicy, clock=time.monotonic):
        self.clock = clock
        self.commit = checkout_revision()
        self.factory = policy
        self.demo_root = runs / "abotn/abotn-pointnav-smoke-9/outdoor/20260212160022/traj_10"
        self.demo_available = (self.demo_root / "trajectory.csv").is_file() and (
            self.demo_root / "frames"
        ).is_dir()
        self.pair_key = ""
        self.pair_until = 0.0
        self.events = deque(maxlen=64)
        self.demo_task = None
        self.socket = None
        self.policy = None
        self.owner = None
        self.lease = 0.0
        self.watchers = {}
        self.last_view = 0.0
        self.goal_version = 0
        self.hello = None
        self.id = ""
        self.revision = 0
        self.reason = ""
        self.image = ""
        self.last_packet = None
        self.last_rx = 0.0
        self.arrivals = deque(maxlen=32)
        self.trace = deque(maxlen=256)
        self.size = None

    def log(self, text, level="info"):
        self.events.appendleft(dict(at=int(time.time() * 1000), text=text, level=level))

    def connect(self, hello, ws=None):
        if self.id:
            raise ValueError("device busy")
        self.id = uuid4().hex
        self.pair_key = ""
        self.revision = 0
        self.reason = ""
        self.events.clear()
        self.arrivals.clear()
        self.trace.clear()
        self.hello = hello
        self.socket = ws
        self.last_rx = self.clock()
        self.last_view = self.last_rx
        self.log(
            {
                "shadow": "Orin 已配对 · 只读模式",
                "live": "Orin 已配对 · 实机待命",
                "replay": "接入回放流 · 无执行通道",
            }[hello.mode]
        )
        return self.id

    def consume(self, bearer):
        ok = (
            not self.id
            and self.pair_key
            and self.clock() < self.pair_until
            and secrets.compare_digest(bearer.encode(), ("Bearer " + self.pair_key).encode())
        )
        if ok:
            self.pair_key = ""
        return bool(ok)

    def detach(self, reason):
        self.end(reason)
        self.reason = reason
        self.id = ""
        self.socket = self.hello = self.last_packet = self.size = None
        self.image = ""
        self.trace.clear()
        self.arrivals.clear()
        self.log(reason, "warn")

    def end(self, reason):
        if self.policy:
            self.policy.close(reason)
        self.revision += 1
        self.owner = None
        self.policy = None

    def hold(self, reason):
        if self.policy and self.policy.r.state == "RUNNING":
            self.policy.cancel_pending()
            self.policy.command(Command(kind="hold"))
            self.policy.error = ""
            self.revision += 1
            self.owner = None
            self.log(reason, "warn")

    def check(self):
        if not self.id:
            return
        p = self.policy
        if p and p.r.state == "RUNNING":
            if p.r.goal_version != self.goal_version:
                self.goal_version = p.r.goal_version
                self.revision += 1
                self.log("切换任务阶段")
            if self.clock() >= self.lease:
                self.hold("控制页心跳超时，已撤销轨迹")
            elif self.clock() - self.last_rx >= STALE_FRAME:
                self.hold("画面超时，等待人工恢复")
            elif p.error:
                self.hold(
                    "视觉无法确认到达，请人工核对"
                    if p.error == "unverified"
                    else "推理异常，检查导航服务后重试"
                )
        if p and p.r.state == "ENDED" and self.owner:
            self.revision += 1
            self.owner = None
            self.log("模型建议终止 · 请核实是否到达")

    def sample(self, s):
        prev = self.last_packet
        if (
            s.seq != (prev.seq + 1 if prev else 1)
            or (prev and s.captured <= prev.captured)
            or s.revision > self.revision
        ):
            raise ValueError("nonmonotonic input")
        if len(s.telemetry.ranges) not in (0, 36) or s.telemetry.ack >= s.seq:
            raise ValueError("unexpected telemetry")
        jpeg, size = decode(s.image)
        if self.size and self.size != size:
            raise ValueError("camera changed")
        self.check()
        self.size = size
        self.image = s.image
        self.last_packet = s
        self.last_rx = self.clock()
        self.arrivals.append(self.last_rx)
        t = s.telemetry
        if t.pose and (not self.trace or math.dist(self.trace[-1][:2], t.pose[:2]) >= 0.02):
            self.trace.append(t.pose)
        if self.hello.mode == "live" and (t.block or t.trip):
            reason = "本地保护 · " + (t.trip or t.block)
            if t.trip and t.block in {"trajectory", "expired"}:
                fault = "轨迹源帧过期或不可用" if t.block == "expired" else t.trip
                reason = f"{fault} · 运动锁定，确认停稳后断开并重新配对"
                if (not prev or not prev.telemetry.trip) and (
                    not self.policy or self.policy.r.state != "RUNNING"
                ):
                    self.log(reason, "warn")
            self.hold(reason)
        p = self.policy
        if p and s.revision == self.revision and p.r.state in {"RUNNING", "HOLD_PENDING", "HELD"}:
            p.observe(Frame(f"rgb-{s.seq}", s.seq, s.captured, jpeg), t.ack, t.receipt)
        return self.reply(s)

    def reply(self, s):
        self.check()
        p = self.policy
        running = bool(
            p and p.r.state == "RUNNING" and s.revision == self.revision and not (p.last and p.last["stop"])
        )
        return dict(seq=s.seq, revision=self.revision, run=running, plan=p.waiting if running else None)

    async def edge_reply(self, s):
        """Catch a result that just missed this upload without queuing more frames."""
        device, policy = self.id, self.policy
        pending = policy.pending if policy else None
        reply = self.sample(s)
        if (
            pending is not None
            and policy.pending is pending
            and reply["run"]
            and reply["plan"] is None
            and s.rtt is not None
            and s.rtt < 120
        ):
            # A timeout must not cancel inference. Recheck the operator lease,
            # task revision, STOP and connection identity after yielding.
            await asyncio.wait({pending}, timeout=RESULT_GRACE)
            if self.id != device or self.last_packet is not s:
                raise ValueError("device changed while awaiting prediction")
            return self.reply(s)
        return reply

    def snapshot(self, who, last="", *, include_image=True):
        self.check()
        s = self.last_packet
        key = f"{self.id}-{s.seq}" if s else ""
        fps = 0
        if len(self.arrivals) > 1:
            fps = round((len(self.arrivals) - 1) / max(0.001, self.arrivals[-1] - self.arrivals[0]), 1)
        return dict(
            protocol=PROTOCOL,
            commit=self.commit,
            id=self.id,
            revision=self.revision,
            demo=self.demo_available,
            device=self.hello.model_dump() if self.hello else None,
            mine=self.owner == who,
            events=list(self.events),
            policy=self.policy.snapshot() if self.policy else None,
            key=key,
            image=self.image if key != last and include_image else "",
            size=self.size,
            seq=s.seq if s else 0,
            fps=fps,
            age=round((self.clock() - self.last_rx) * 1000) if s else None,
            rtt=s.rtt if s else None,
            telemetry=s.telemetry.model_dump() if s else None,
            trace=list(self.trace),
        )

    def command(self, action, who):
        self.check()
        op = action.op
        if op in {"pair", "demo"}:
            if self.id:
                raise HTTPException(409, "已有设备接入，请先断开")
            if op == "pair":
                self.pair_key = secrets.token_urlsafe(24)
                self.pair_until = self.clock() + 180
                return {"code": self.pair_key, "ttl": 180}
            if not self.demo_available:
                raise HTTPException(409, "本机没有演练所需的 ABotN 存档")
            self.connect(Hello(protocol=PROTOCOL, mode="replay", interface="ABotN", camera="pinhole"))
            self.demo_task = asyncio.create_task(self.demo(self.id))
            return {"ok": True}
        if not self.id or action.device != self.id:
            raise HTTPException(409, "设备已变化，请刷新")
        # Any authenticated observer may request a stop. A stale start is never valid.
        if op == "hold":
            self.hold("已撤销后续轨迹，等待本地反馈")
            return {"ok": True}
        if op == "end":
            self.end("user_end")
            self.log("任务已结束，保留取流")
            return {"ok": True}
        if op == "disconnect":
            self.detach("已断开设备")
            return {"ok": True}
        if self.owner and self.owner != who:
            raise HTTPException(409, "其他页面正在控制，当前只可暂停或结束")
        if action.revision != self.revision:
            raise HTTPException(409, "任务版本已更新，请重新确认")
        if not self.last_packet or self.clock() - self.last_rx >= STALE_FRAME:
            raise HTTPException(409, "等待新鲜画面")
        if op in {"start", "resume", "interrupt", "replace", "append"} and self.hello.mode == "live":
            t = self.last_packet.telemetry
            if not action.confirm_live or t.block or t.trip or self.watchers.get(who, 0) <= self.clock():
                raise HTTPException(409, "请在现场检查保护条件，并确认实机操作")
        p = self.policy
        if op not in {"resume"} and not action.text:
            raise HTTPException(422, "请输入指令")
        if op == "start":
            if p and p.r.state != "ENDED":
                raise HTTPException(409, "请先结束当前任务")
            self.end("new_session")
            self.policy = self.factory(action.text, self.hello.camera, vision=action.vision)
            self.log("开始推理 · " + action.text)
        else:
            if not p or p.r.state not in {"RUNNING", "HELD"}:
                raise HTTPException(409, "当前无可操作任务")
            if op == "monitor" and not p.vision:
                raise HTTPException(409, "请在开始任务前启用视觉复核")
            if op not in {"resume", "query"} and p.r.state != "RUNNING":
                raise HTTPException(409, "请先恢复本次任务")
            if op == "resume" and p.r.state != "HELD" and not p.r.stack:
                raise HTTPException(409, "没有可恢复的任务")
            version = p.r.goal_version
            result = p.command(Command(kind=op, text=action.text))
            if not result["accepted"]:
                raise HTTPException(409, "任务已失效")
            if p.r.goal_version != version or op == "resume":
                p.cancel_pending()
                self.revision += 1
            self.log(
                {
                    "resume": "已恢复任务",
                    "query": "提问",
                    "monitor": "沿途观察",
                    "interrupt": "临时改道",
                    "replace": "更改目标",
                    "append": "追加目标",
                }[op]
                + (" · " + action.text if action.text else "")
            )
        if self.policy.r.state == "RUNNING":
            self.goal_version = self.policy.r.goal_version
            self.owner = who
            self.lease = self.clock() + OPERATOR_TTL
        return {"ok": True}

    async def demo(self, device_id):
        try:
            with (self.demo_root / "trajectory.csv").open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            seq = 0
            # Loop the recorded images for diagnostics only. No simulated sensor values.
            while self.id == device_id:
                if self.clock() - self.last_view >= 30:
                    self.detach("演练无人查看，已关闭")
                    return
                row = rows[seq % len(rows)]
                img = self.demo_root / "frames" / f"{int(row['step']):08d}.jpg"
                jpeg = await asyncio.to_thread(img.read_bytes)
                if self.id != device_id:
                    return
                if seq % len(rows) == 0:
                    self.trace.clear()
                seq += 1
                pose = tuple(float(row[v]) for v in ("x", "y", "yaw_rad"))
                ack = self.policy.waiting["source"] if self.policy and self.policy.waiting else 0
                self.sample(
                    Sample(
                        seq=seq,
                        captured=self.clock(),
                        revision=self.revision,
                        image=base64.b64encode(jpeg).decode(),
                        telemetry=Sensors(pose=pose, ack=ack, receipt="preview"),
                    )
                )
                await asyncio.sleep(0.20)
        except Exception:
            if self.id == device_id:
                self.detach("存档帧读取失败")


def routes(hub: Hub, access):
    router = APIRouter(prefix="/v1/go2")

    @router.get("")
    async def status():
        return hub.snapshot(("", ""), include_image=False)

    @router.post("/action")
    async def action(request: Request, data: Action, x_duplex_tab: Annotated[str, Header()]):
        return hub.command(data, controller(request.state.user, x_duplex_tab))

    @router.websocket("/watch")
    async def watch(ws: WebSocket):
        cookie = ws.cookies.get(COOKIE)
        user = access.verify(cookie)
        if not user or not same_origin(ws, required=True):
            await ws.close(4401)
            return
        await ws.accept()
        who = None
        try:
            while True:
                poll = Watch.model_validate_json(await asyncio.wait_for(ws.receive_text(), 4))
                if not access.verify(cookie):
                    await ws.close(4401)
                    return
                tab = controller(user, poll.tab)
                if who and who != tab:
                    raise ValueError("tab changed")
                who = tab
                hub.check()
                if poll.visible:
                    hub.last_view = hub.clock()
                    hub.watchers[who] = hub.last_view + OPERATOR_TTL
                else:
                    hub.watchers.pop(who, None)
                if hub.owner == who:
                    if poll.visible:
                        hub.lease = hub.clock() + OPERATOR_TTL
                    else:
                        hub.hold("控制页已切入后台")
                snapshot = hub.snapshot(who, poll.last, include_image=poll.visible)
                if not poll.visible:
                    # A hidden tab hasn't received the JPEG for this key.
                    snapshot["key"] = ""
                await ws.send_json(snapshot)
                await asyncio.sleep(0.06)
        except (WebSocketDisconnect, TimeoutError, RuntimeError):
            return
        except (ValueError, HTTPException):
            await ws.close(4400)
        finally:
            hub.watchers.pop(who, None)
            if who and hub.owner == who:
                hub.hold("控制页面已断开，等待人工恢复")

    @router.websocket("/edge")
    async def edge(ws: WebSocket):
        if ws.headers.get("origin") is not None or not hub.consume(ws.headers.get("authorization", "")):
            await ws.close(4401)
            return
        await ws.accept()
        device_id = None
        reason = "Orin 连接中断 · 重新配对后才能继续"
        try:
            hello = Hello.model_validate_json(await asyncio.wait_for(ws.receive_text(), 5))
            device_id = hub.connect(hello, ws)
            await ws.send_json(dict(protocol=PROTOCOL, id=device_id, mode=hello.mode))
            while hub.id == device_id:
                data = json.loads(await asyncio.wait_for(ws.receive_text(), 2.5))
                if hub.id != device_id:
                    break
                if isinstance(data, dict) and "trip" in data:
                    reason = "Orin 保护锁定 · " + str(data["trip"])[:40]
                    break
                sample = Sample.model_validate(data)
                await ws.send_json(await hub.edge_reply(sample))
                if (
                    sample.telemetry.block in {"trajectory", "expired"}
                    and sample.telemetry.trip
                    and hub.clock() - hub.last_view >= 30
                ):
                    reason = "轨迹已锁定，诊断画面无人查看，已断开"
                    break
            await ws.close()
        except (WebSocketDisconnect, TimeoutError, RuntimeError):
            pass
        except (OSError, ValueError, TypeError, Image.DecompressionBombError):
            reason = "设备数据无效，已断开"
            await ws.close(4400)
        finally:
            if device_id and hub.id == device_id:
                hub.detach(reason)

    return router
