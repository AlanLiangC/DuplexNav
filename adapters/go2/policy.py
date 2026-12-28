"""DuplexNav session for a real camera. No simulation actions or recovery moves."""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from dataclasses import asdict
from statistics import median
from uuid import uuid4

from brain.observer import Observer
from brain.vision import Vision
from contracts.messages import Command
from memory.journal import Journal
from nav.lightnav import Frame, Navigator
from runtime.reducer import Runtime

NAV_TIMEOUT = 3.0


class FieldPolicy:
    """One in-flight prediction, no backlog. Only Runtime.commit can publish a proposal."""

    def __init__(self, instruction, camera, *, vision=False, navigator=None):
        self.run_id = uuid4().hex
        self.r = Runtime(instruction, Journal(self.run_id, 1), explicit_visits=False)
        # Keep diagnostics bounded during long sessions without recording camera images.
        self.r.journal.events = deque(self.r.journal.events, maxlen=2048)
        self.nav = navigator or Navigator(camera=camera, timeout=NAV_TIMEOUT, history=0)
        self.vision = Vision(timeout=6) if vision else None
        self.observer = Observer(self.r, self.vision, "off") if vision else None
        self.pending = None
        self.waiting = None
        self.last = None
        self.error = ""
        self.latencies = deque(maxlen=60)
        self.created = time.monotonic()
        self.capture_start = None
        self.closed = False
        self.r.say("已接收任务，等待下一张相机画面。", cause="start")

    def command(self, cmd: Command):
        r = self.r
        result = r.command(cmd)
        if result.get("needs_vision"):
            if self.observer:
                self.observer.ask(cmd.text, result["revision"])
            else:
                r.say("本局未开启视觉复核。可询问任务进度或起点。", cause="vision")
        return result

    def predict(self, ticket, frame):
        # Even a pause with the same goal invalidates the old visual history.
        session = f"{ticket.session_id}-{ticket.goal_version}"
        if self.nav.session_id != session:
            self.nav.reconnects = 0
            self.nav.reset(session, ticket.instruction)
        pred = self.nav.predict(frame)
        if (
            self.nav.reconnects
            or len(pred.points) != 10
            or any(not all(map(math.isfinite, p)) or math.hypot(*p[:2]) > 3 for p in pred.points)
        ):
            raise ValueError("invalid or reconnected navigation")
        return pred

    async def decide(self, ticket, frame):
        r = self.r
        begin = time.monotonic()
        try:
            pred = await asyncio.to_thread(self.predict, ticket, frame)
            if self.closed or not r.current(ticket):
                return
            if time.monotonic() - begin > NAV_TIMEOUT:
                raise TimeoutError()
            self.latencies.append(round(pred.latency_ms))
            self.last = dict(
                source=frame.step_id,
                points=pred.points,
                stop=pred.stop,
                ms=round(pred.latency_ms),
                dt=self.nav.dt,
            )
            if pred.stop and self.vision:
                # Stand still while checking STOP. No simulator-only "approach" or reverse.
                self.last["checking"] = True
                evidence = await asyncio.to_thread(
                    self.vision.inspect,
                    "Is the destination of this instruction visibly reached in this frame? "
                    + ticket.instruction,
                    [frame],
                )
                if self.closed or not r.current(ticket):
                    return
                self.last["checking"] = False
                r.emit("vision.result", tool="stop", **asdict(evidence))
                r.say(evidence.answer, cause="vision", evidence_ids=[frame.observation_id])
                if evidence.verdict != "yes" or evidence.confidence < 0.7 or evidence.error:
                    self.error = "unverified"
                    return
            self.commit(frame, ticket, pred)
        except Exception as exc:
            if not self.closed and r.current(ticket):
                self.error = "inference"
                r.emit("go2.error", error=type(exc).__name__)
        finally:
            self.pending = None

    def commit(self, frame, ticket, pred):
        def submit(action):
            if action != "STOP":
                self.waiting = dict(source=frame.step_id, points=pred.points)
            return {"action_id": "go2-%s" % frame.step_id}

        action = "STOP" if pred.stop else {"kind": "proposal", "parameters": {"points": pred.points}}
        if self.r.commit(ticket, action, submit, evidence="go2_camera") and pred.stop:
            self.r.finish("model_stop")

    def observe(self, frame: Frame, ack, receipt):
        r = self.r
        if self.closed:
            return
        if self.capture_start is None:
            self.capture_start = frame.sim_time_s
        frame = Frame(
            frame.observation_id, frame.step_id, frame.sim_time_s - self.capture_start, frame.jpeg
        )
        feedback = None
        if (
            self.waiting
            and ack == self.waiting["source"]
            and receipt in {"preview", "sent", "expired", "halt"}
        ):
            feedback = receipt
            self.waiting = None
        decision = r.state == "HOLD_PENDING" or (
            r.state == "RUNNING" and not self.waiting and not self.pending
        )
        if not decision and r.state == "RUNNING":
            # Camera preview stays live. Do not advance the decision boundary during inference.
            return
        r.observe(frame, decision=decision, feedback=feedback)
        if self.observer:
            self.observer.consider()
        if not self.pending and not self.error and (ticket := r.ticket()):
            self.pending = asyncio.create_task(self.decide(ticket, frame))

    def cancel_pending(self):
        with self.r.gate:
            self.waiting = None
            self.last = None
            if self.r.in_flight:
                self.r.emit("go2.revoked", source=self.r.in_flight["source"])
                self.r.in_flight = None

    def snapshot(self):
        r = self.r
        with r.gate:
            return dict(
                run_id=self.run_id,
                state=r.state,
                goal=r.active.goal if r.active else "",
                goal_version=r.goal_version,
                dialogue=r.dialogue[-16:],
                decisions=r.decision,
                tasks=[dict(text=t.goal, state=t.state) for t in r.tasks[-12:]],
                prediction=self.last,
                busy=bool(self.pending),
                vision=self.vision is not None,
                median_ms=median(self.latencies) if self.latencies else None,
                timings=list(self.latencies),
                elapsed=round(time.monotonic() - self.created),
            )

    def close(self, reason):
        if self.closed:
            return
        self.closed = True
        self.r.finish(reason)
        if self.observer:
            self.observer.close()
        self.r.journal.close()

        def release():
            self.nav.close()
            if self.vision:
                self.vision.close()

        loop = asyncio.get_running_loop()
        if self.pending:
            self.pending.add_done_callback(lambda _: loop.run_in_executor(None, release))
        else:
            loop.run_in_executor(None, release)
