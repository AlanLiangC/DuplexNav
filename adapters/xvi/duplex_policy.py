"""Official BasePolicy factory plus the shared policy used by the interactive driver."""

from __future__ import annotations

import math
import os
import re
import time
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from policy import BasePolicy

from brain.observer import Observer
from brain.vision import Vision
from contracts.messages import Mode, Profile
from memory.journal import Journal
from nav.lightnav import Frame, Navigator
from nav.revisit import Revisit
from nav.spatial import SpatialSupervisor
from nav.supervisor import Supervisor, is_coverage, is_return
from nav.xvi_action import fit_prefix, turn
from runtime.controls import Feed
from runtime.reducer import Runtime


class EndEpisode(Exception):
    pass


class DuplexPolicy(BasePolicy):
    def __init__(
        self,
        *,
        profile=Profile.BASE,
        arc_limit_m=0.55,
        mode=Mode.EVAL,
        observer="hybrid",
        interventions=(),
        opening=None,
        stop_rule="verified",
        room_search=False,
        navigator=None,
        vision=None,
    ):
        super().__init__()
        self.profile = Profile(profile)
        if self.profile == Profile.ORACLE:
            raise ValueError("oracle cannot be a model policy")
        self.spatial = self.profile == Profile.SPATIAL
        self.supervise = self.profile in (Profile.DUPLEX, Profile.SPATIAL)
        self.progress = self.profile == Profile.PROGRESS
        self.stream = self.progress or self.supervise or mode == Mode.LAB
        self.nav = navigator or Navigator()
        self.vision = vision or (Vision() if self.supervise or mode == Mode.LAB else None)
        self.arc_limit = arc_limit_m
        self.strategy = observer if self.supervise else "off"
        self.mode = Mode(mode)
        if stop_rule not in {"direct", "staged", "verified"} or (
            stop_rule != "verified" and (self.mode != Mode.EVAL or self.profile != Profile.DUPLEX)
        ):
            raise ValueError("unsupported stop rule")
        self.stop_rule = stop_rule
        if room_search and not self.spatial:
            raise ValueError("room search requires the spatial profile")
        self.room_search = room_search
        self.interventions = list(interventions)
        if opening and self.mode != Mode.LAB:
            raise ValueError("benchmark policy cannot have an opening command")
        self.opening = opening
        self.runtime = self.feed = self.observer = None

    def reset(self, task: dict, *, journal: Journal | None = None):
        self.close_episode()
        super().reset({"instruction": task["instruction"]})
        if journal is None:
            path = os.getenv("DUPLEX_TELEMETRY")
            journal = Journal(
                "sdk-" + uuid4().hex[:10], self.episode_idx, Path(path) / uuid4().hex if path else None
            )
        self.runtime = r = Runtime(
            self.instruction,
            journal,
            supervise=(self.supervise and self.stop_rule != "direct") or self.mode == Mode.LAB,
            explicit_visits=self.spatial,
        )
        if self.vision:
            self.observer = Observer(r, self.vision, self.strategy)
        self.supervisor = (
            SpatialSupervisor(room_search=self.room_search)
            if self.spatial
            else Supervisor(verify_stop=self.stop_rule == "verified")
        )
        self._last_frame_t = None
        self._frames_buffered = self._gaps = 0
        self._home_description = None
        self.revisit = None
        self._normalized = {}
        self._pending_buffers = []
        self.nav.reconnects = 0
        r.emit(
            "policy.ready",
            profile=self.profile.value,
            stop_rule=self.stop_rule
            if self.profile == Profile.DUPLEX
            else ("spatial" if self.spatial else "model"),
            progress=self.progress,
            room_search=self.room_search,
            rgb_stream=self.stream,
            camera=self.nav.camera,
            embodiment="checkpoint_default",
            arc_limit_m=self.arc_limit,
        )
        if self.mode == Mode.LAB:
            path = journal.path / "commands.jsonl" if journal.path else None
            self.feed = Feed(r, path, self.interventions, self.control)
            self._opening_pending = self.opening
            if not self._opening_pending:
                self.feed.start()

    def close_episode(self, reason="reset", *, failed=False):
        if self.feed:
            self.feed.close()
            self.feed = None
        if self.observer:
            self.observer.close()
            self.observer = None
        if self.runtime:
            if self.spatial:
                self.supervisor.trail.close()
            with self.runtime.gate:
                self.runtime.emit(
                    "policy.stats",
                    history_frames=self._frames_buffered,
                    missing_intervals=self._gaps,
                    reconnects=self.nav.reconnects,
                )
                self.runtime.finish(reason, failed=failed)
                self.runtime.journal.close()
            self.runtime = None
        self.nav.close()
        self.nav.history.clear()

    def close(self):
        self.close_episode("closed")
        if self.vision:
            self.vision.close()

    def control(self, command, **kwargs):
        if self.mode != Mode.LAB:
            raise PermissionError("benchmark runs cannot be controlled")
        with self.runtime.gate:
            seen = command.event_id in self.runtime.receipts
            receipt = self.runtime.command(command, **kwargs)
            if not seen and receipt.get("needs_vision"):
                self.observer.ask(command.text, receipt["revision"])
            return receipt

    def _observe(self, obs, decision):
        frame = Frame.decode(obs, self.decode_rgb_bytes)
        if self._last_frame_t is not None and self.stream:
            self._gaps += max(0, round((frame.sim_time_s - self._last_frame_t) / self.nav.dt) - 1)
        self._last_frame_t = frame.sim_time_s
        self.runtime.observe(frame, decision=decision)
        if decision and self.mode == Mode.LAB and self._opening_pending:
            # The first frame is now retrievable. No prediction or ticket for
            # the original instruction may race a confirmed replacement. Apply
            # queued controller/lease messages *after* the opening, so a HOLD
            # issued during scene loading remains authoritative.
            command, self._opening_pending = self._opening_pending, None
            receipt = self.control(command, source="opening")
            if not receipt["accepted"] or receipt["intent"] != command.kind:
                raise RuntimeError("opening command was not applied")
            self.feed.poll()
            self.feed.start()
        if self.observer:
            self.observer.consider()
        return frame

    def on_progress(self, observation):
        frame = self._observe(observation, False)
        if self.progress and self.runtime.session_id == self.nav.session_id:
            # A change of authority drops pending frames from the old task.
            self._pending_buffers.append((self.nav.session_id, frame))
            self._pending_buffers = self._pending_buffers[-64:]

    def _goal_text(self, ticket):
        task = self.runtime.active
        original = ticket.instruction
        if self.stop_rule == "direct":
            # Preserve the complete original instruction including every visit.
            # This arm cannot stop on a deliberately truncated first stage.
            return original
        if ticket.session_id in self._normalized:
            return self._normalized[ticket.session_id]
        goal = original
        r = self.runtime
        if self.vision:
            if re.search(r"[\u4e00-\u9fff]", goal):
                goal = self.vision.navigation_text(goal)
            elif self.supervise and re.search(r"\binfer which\b", goal, re.IGNORECASE):
                goal = self.vision.navigation_text(goal, infer=True)
            elif self.supervise and is_coverage(original):
                goal = (
                    "Go to the "
                    + re.sub(r"^Find every ", "", goal.split(". Approach each")[0], flags=re.I)
                    + "."
                )
            if is_return(original):
                if self._home_description is None and r.memory.home:
                    ev = self.vision.inspect(
                        "Describe a distinctive landmark by the initial camera position. "
                        "Is any identifiable landmark nearby?",
                        [r.memory.home],
                        english=True,
                    )
                    r.emit("vision.result", tool="origin", **asdict(ev), stale=not r.current(ticket))
                    self._home_description = (
                        ev.answer if ev.verdict == "yes" and ev.confidence >= 0.65 else ""
                    )
                if self._home_description:
                    goal = f"{goal} The original starting view: {self._home_description}"
            if task and task.relocation == "relocalize" and task.resume_anchor in r.memory.anchors:
                anchor = r.memory.anchors[task.resume_anchor]
                ev = self.vision.inspect(
                    "Does the second image show the place in the first view? If uncertain answer unknown.",
                    [anchor, r.boundary],
                )
                r.emit("vision.result", tool="relocalize", **asdict(ev), stale=not r.current(ticket))
                with r.gate:
                    if r.current(ticket):
                        if ev.verdict == "yes" and ev.confidence >= 0.75:
                            task.relocation = "visual_match"
                        else:
                            task.relocation = "unconfirmed"
                            r.say(
                                "无法确认中断位置，已重建视觉会话，将按剩余目标重新定位。",
                                cause="relocalize",
                                evidence_ids=list(ev.evidence_frame_ids),
                            )
        self._normalized[ticket.session_id] = goal
        return goal

    def _predict(self, frame, ticket):
        r = self.runtime
        if self.nav.session_id != ticket.session_id or self.nav.last_id == frame.observation_id:
            # A HOLD may invalidate an in-progress decision at the same observation.
            # Rebuild its visual context without consuming the decision twice.
            same_session = self.nav.session_id == ticket.session_id
            prior = [f for f in self.nav.history if f.step_id < frame.step_id] if same_session else []
            goal = self._goal_text(ticket)
            self.nav.reset(ticket.session_id, goal)
            r.emit(
                "nav.connected",
                instruction=goal,
                prior_frames=len(prior),
                dt_s=self.nav.dt,
                ticket=asdict(ticket),
            )
            for previous in prior:
                self.nav.buffer(previous)
        buffered = self._pending_buffers
        self._pending_buffers = []
        for session, previous in buffered:
            if session == ticket.session_id and previous.step_id < frame.step_id and r.current(ticket):
                self._frames_buffered += int(self.nav.buffer(previous))
        start = time.monotonic()
        r.emit("nav.inference", ticket=asdict(ticket), buffered_total=self._frames_buffered)
        prediction = self.nav.predict(frame)
        with r.gate:
            stale = not r.current(ticket)
            value = asdict(prediction)
            if not stale:
                r.last_prediction = value
            r.emit(
                "nav.prediction",
                **value,
                stale=stale,
                ticket=asdict(ticket),
                roundtrip_ms=(time.monotonic() - start) * 1000,
            )
            r.save()
        return prediction

    def _decide(self, ticket, frame):
        r = self.runtime
        if self.mode == Mode.LAB:
            with r.gate:
                if not r.current(ticket):
                    return None, "expired"
                task = r.active
                if task.report_id and (not self.revisit or self.revisit.session != ticket.session_id):
                    self.revisit = Revisit(
                        ticket, task.report_id, r.memory.anchors.get(task.reference_frames[-1])
                    )
            if task.report_id:
                if self.supervise:
                    self.supervisor.start(ticket)
                if self.spatial:
                    self.supervisor.trail.observe(frame, r)
                return self.revisit.next(self, ticket, frame)
        if self.supervise:
            self.supervisor.start(ticket)
            if self.spatial:
                step = self.supervisor.before_model(self, ticket, frame)
                if step:
                    return step
            if self.supervisor.home_turns > 0:
                return turn(math.pi / 2), "turn_back"
        pred = self._predict(frame, ticket)
        if not r.current(ticket):
            return None, "expired"
        if not self.supervise:
            return ("STOP" if pred.stop else fit_prefix(pred.points, self.arc_limit)), "model"
        return self.supervisor.decide(self, ticket, frame, pred)

    def _reference_stop(self, ticket, frame, cause):
        """Never mark a reported object as revisited on the navigation token alone."""
        r = self.runtime
        with r.gate:
            if not r.current(ticket) or not r.active.report_id or cause == "search_exhausted":
                return cause
            reference = r.active.reference_frames[-1]
            first = r.memory.anchors.get(reference)
            ident = r.active.report_id
        if first is None or first.step_id >= frame.step_id:
            return "reference_unconfirmed"
        reply = self.vision.inspect(
            "The first view is an earlier observation. Is the same physical object clearly visible "
            "in the SECOND image? Check the target itself, its shape and fixed surroundings. "
            "It may be near or far. Similar objects and a room match alone do not count. If missing "
            "answer no, if ambiguous answer unknown. Target: " + ticket.instruction,
            [first, frame],
        )
        with r.gate:
            stale = not r.current(ticket)
            match = bool(
                not stale
                and not reply.error
                and reply.verdict == "yes"
                and reply.confidence >= 0.8
                and {reference, frame.observation_id} <= set(reply.evidence_frame_ids)
            )
            r.emit(
                "vision.result",
                tool="revisit",
                report_id=ident,
                stale=stale,
                matched=match,
                **asdict(reply),
                uncertainty=reply.uncertainty,
            )
        return "reference_recognized" if match else "reference_unconfirmed"

    def decide(self, observation, dispatch):
        r = self.runtime
        self.step += 1
        frame = self._observe(observation, True)
        while True:
            with r.gate:
                while r.state in {"HELD", "IDLE", "HOLD_PENDING"}:
                    r.gate.wait(timeout=0.5)
                ticket = r.ticket()
                if ticket is None:
                    raise EndEpisode(r.reason or "no_authority")
            try:
                action, cause = self._decide(ticket, frame)
            except Exception as exc:
                if r.current(ticket):
                    r.emit("nav.error", error=str(exc)[:400])
                    raise
                action, cause = None, "expired"
            if r.commit(ticket, action, dispatch, evidence=cause):
                if self.revisit and self.revisit.session == ticket.session_id:
                    self.revisit.committed(action, cause)
                if self.supervise:
                    self.supervisor.committed(action, cause)
                self.record_action(action, cause=cause)
                return action

    def act(self, observation):
        # The upstream BasePolicy callback is the handoff boundary for standard
        # evaluation. The interactive driver instead supplies a synchronous ACK.
        return self.decide(observation, lambda _: {})


def create():
    return DuplexPolicy(
        profile=os.getenv("DUPLEX_PROFILE", "lightnav"),
        arc_limit_m=float(os.getenv("DUPLEX_ARC_M", "0.55")),
    )


if __name__ == "__main__":
    DuplexPolicy.cli()
