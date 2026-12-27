"""Durable incoming turn log. Only the lab and debug processes open a reader."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from contracts.messages import Command, Intervention
from runtime.reducer import Runtime


class Feed:
    def __init__(
        self,
        runtime: Runtime,
        path: Path | None,
        interventions: list[Intervention],
        handle,
        idle_limit_s=75,
    ):
        self.runtime, self.path, self.handle = runtime, path, handle
        self.offset = 0
        self.waiting = list(interventions)
        self.triggered: list[tuple[int, Intervention]] = []
        self.stop = threading.Event()
        self.idle_limit_s = idle_limit_s
        self.thread = threading.Thread(target=self._serve, name="turns", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def close(self):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)

    def poll(self):
        r = self.runtime
        if self.path and self.path.exists():
            with self.path.open("rb") as f:
                f.seek(self.offset)
                while line := f.readline():
                    if not line.endswith(b"\n"):
                        break
                    self.offset = f.tell()
                    try:
                        msg = json.loads(line)
                        self.handle(
                            Command.model_validate(msg["command"]),
                            source=msg.get("source", "text"),
                            received_ns=msg.get("received_ns"),
                        )
                    except (KeyError, ValueError, TypeError) as exc:
                        r.emit("command.invalid", error=str(exc)[:250])
        with r.gate:
            now = time.monotonic_ns()
            for entry in self.waiting[:]:
                if r.submitted < entry.after_action or r.walks < entry.after_walk:
                    continue
                if entry.min_stage > 1 and (not r.active or r.active.stage + 1 < entry.min_stage):
                    continue
                if entry.when_held and r.state != "HELD":
                    continue
                if entry.when_reported and not any(
                    r.active
                    and m.owner == r.active.id
                    and m.reported_stage == r.active.stage
                    and m.reported
                    and not m.expired
                    and not m.visited
                    and len(set(m.observations)) >= 2
                    for m in r.monitors.values()
                ):
                    continue
                self.waiting.remove(entry)
                if entry.when_reported:
                    # A late response to a particular report must never steer
                    # a replacement goal that happened to start in the delay.
                    c = entry.command
                    bound = c.model_copy(
                        update={
                            "epoch": r.epoch if c.epoch is None else c.epoch,
                            "goal_version": r.goal_version if c.goal_version is None else c.goal_version,
                        }
                    )
                    entry = entry.model_copy(update={"command": bound})
                self.triggered.append((now + entry.offset_ms * 1_000_000, entry))
        for due, entry in self.triggered[:]:
            if now >= due:
                self.triggered.remove((due, entry))
                self.handle(entry.command, source="script", received_ns=now)
        if (
            r.state in {"HELD", "IDLE"}
            and r.hold_since
            and (time.time() * 1000 - r.hold_since) > self.idle_limit_s * 1000
        ):
            with r.gate:
                if r.state in {"HELD", "IDLE"}:
                    r.reason, r.state = "hold_expired", "ENDING"
                    r.emit("motion.hold_expired", seconds=self.idle_limit_s)
                    r.save()

    def _serve(self):
        while not self.stop.wait(0.025):
            try:
                self.poll()
            except Exception as exc:
                with self.runtime.gate:
                    self.runtime.emit("control.error", error=str(exc)[:250])
                    self.runtime.command(Command(kind="hold"), source="watchdog")
                self.stop.wait(0.2)
