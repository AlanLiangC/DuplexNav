"""Bounded visual queries and proactive checks, independent of the actuation gate."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from brain.vision import Evidence, Vision
from nav.supervisor import is_coverage
from runtime.reducer import Runtime


class Observer:
    def __init__(self, runtime: Runtime, vision: Vision, strategy: str):
        self.r, self.vision, self.strategy = runtime, vision, strategy
        self.background = ThreadPoolExecutor(1, thread_name_prefix="observe")
        self.interactive = ThreadPoolExecutor(2, thread_name_prefix="ask")
        self._pending = None
        self._last = -100.0
        self._closed = threading.Event()
        self._cursor = 0
        self._last_topic = ""
        self._queries = threading.BoundedSemaphore(3)

    def close(self):
        self._closed.set()
        self.background.shutdown(wait=False, cancel_futures=True)
        self.interactive.shutdown(wait=False, cancel_futures=True)

    def _current(self, version, session):
        return (
            not self._closed.is_set()
            and self.r.state not in {"ENDED", "FAILED", "ENDING"}
            and self.r.goal_version == version
            and self.r.session_id == session
        )

    def _record(self, kind, reply: Evidence, stale, **extra):
        self.r.emit(
            "vision.result", tool=kind, stale=stale, uncertainty=reply.uncertainty, **asdict(reply), **extra
        )

    def ask(self, text: str, revision: int):
        r = self.r
        with r.gate:
            if self._closed.is_set():
                return
            version, session = r.goal_version, r.session_id
            anchor = (r.active and r.active.resume_anchor) or (
                r.stack[-1].resume_anchor if r.stack else None
            )
            previous = r.active.evidence[-1] if r.active and r.active.evidence else None
            cited = next(
                (
                    m["evidence_ids"][-1]
                    for m in reversed(r.dialogue)
                    if m["role"] == "assistant" and m.get("evidence_ids")
                ),
                None,
            )
            selection = r.memory.select(text, resume=anchor, stage=previous, cited=cited)
            frames = list(selection.frames)
            r.emit(
                "vision.selection",
                revision=revision,
                source=selection.reason,
                evidence_frame_ids=[f.observation_id for f in frames],
            )
            if not frames:
                r.say("本局没有对应时刻的画面，暂时无法确认。", cause="no_evidence")
                r.save()
                return
            if not self._queries.acquire(blocking=False):
                r.say("视觉服务正忙，请稍后再试。", cause="busy")
                r.save()
                return
            for f in frames:
                r.memory.pin(f)

        def run():
            try:
                reply = self.vision.inspect(selection.question(text), frames)
                with r.gate:
                    if self._closed.is_set():
                        return
                    stale = not self._current(version, session) or revision != r.dialogue_revision
                    self._record("query", reply, stale, revision=revision, source=selection.reason)
                    if not stale:
                        confident = (
                            not reply.error
                            and reply.verdict != "unknown"
                            and reply.confidence >= 0.65
                            and bool(reply.evidence_frame_ids)
                        )
                        r.say(
                            reply.answer
                            if confident
                            else (
                                "视觉服务暂时无法读取画面。" if reply.error else "仅凭这些画面还无法确认。"
                            ),
                            cause="vision",
                            evidence_ids=list(reply.evidence_frame_ids),
                        )
                    r.save()
            finally:
                self._queries.release()

        self.interactive.submit(run)

    def consider(self):
        """Sample by simulated time. Suppress visual duplicates and never queue a backlog."""
        r = self.r
        with r.gate:
            if self._closed.is_set() or not r.active or r.state != "RUNNING" or not r.memory.latest:
                return
            if self._pending and not self._pending.done():
                return
            frame, change = r.memory.latest, r.memory.last_change
            now = frame.sim_time_s
            candidates = [
                (k, v)
                for k, v in r.monitors.items()
                if v.owner == r.active.id and not (v.reported or v.expired) and now - v.since_s < v.until_s
            ]
            if self.strategy == "off" and not candidates:
                return
            event = (
                change.keyframe
                or change.stagnant >= 2
                or bool(candidates and candidates[0][1].observations)
            )
            gap = now - self._last
            due = self.strategy in {"hybrid", "event"} and event and gap >= (0.8 if candidates else 12)
            due |= self.strategy in {"hybrid", "periodic"} and gap >= (3 if candidates else 24)
            # A user's explicit watch still runs with unsolicited checks disabled.
            due |= self.strategy == "off" and bool(candidates) and gap >= (0.8 if event else 3)
            if not due:
                return
            self._last = now
            key, monitor = candidates[self._cursor % len(candidates)] if candidates else (None, None)
            self._cursor += 1
            images = [frame]
            if monitor and monitor.observations:
                first = r.memory.anchors.get(monitor.observations[-1])
                if not first or monitor.observed_stage != r.active.stage or now - first.sim_time_s > 12:
                    # Keep earlier sightings as memory, never combine two
                    # unrelated stages into a navigable current observation.
                    monitor.observations.clear()
                else:
                    frame = r.memory.corroborating(first.observation_id, monitor.previous_check)
                    if not frame:
                        return
                    images = [first, frame] if monitor.subject else [frame]
            if monitor:
                monitor.previous_check = frame.step_id
            kind = "monitor" if key else "scene"
            question = (
                "Is the object or condition explicitly visible in this image? User request: " + monitor.text
                if monitor
                else "Identify one distinctive visible landmark and its direction in this image. "
                "Is the immediate view clearly blocked by a wall or furniture?"
            )
            if len(images) == 2:
                question = (
                    "The first image is an earlier observation. Is the SAME physical object clearly "
                    "visible in the SECOND image? Check surrounding landmarks. If absent from the second "
                    "image answer no. Describe only the second view, in the past tense. User request: "
                    + monitor.text
                )
            references = []
            if not monitor and is_coverage(r.active.goal):
                kind = "coverage"
                descriptor = r.active.goal
                key = f"instance-{r.active.id}-{r.active.stage}"
                question = (
                    "Does this image show the requested type of object? Identify distinguishing surroundings. "
                    + descriptor
                )
                references = [
                    r.memory.anchors[r.memory.entities[v]["first_seen"]] for v in r.sightings.get(key, [])
                ][:2]
            r.memory.pin(frame)
            version, session = r.goal_version, r.session_id
            r.emit(
                "vision.trigger",
                tool=kind,
                strategy=self.strategy,
                reason="event" if event else "timer",
                question=question,
                frame_id=frame.observation_id,
            )
            start = time.monotonic()

            def run():
                reply = self.vision.inspect(question, images)
                match = None
                if (
                    kind == "coverage"
                    and references
                    and reply.verdict == "yes"
                    and reply.confidence >= 0.7
                    and not self._closed.is_set()
                ):
                    match = self.vision.inspect(
                        "Is the object in the last image demonstrably a different physical instance from "
                        "ALL previous examples? Check fixed surroundings. A viewpoint change is insufficient. "
                        "Answer unknown when uncertain. " + descriptor,
                        [*references, frame],
                    )
                with r.gate:
                    if self._closed.is_set():
                        return
                    stale = (
                        not self._current(version, session)
                        or time.monotonic() - start > 15
                        or (monitor and (monitor.expired or r.monitors.get(key) is not monitor))
                    )
                    self._record(kind, reply, bool(stale), key=key)
                    if stale or reply.error or reply.confidence < 0.7 or reply.verdict == "unknown":
                        return
                    if kind == "coverage" and reply.verdict == "yes":
                        if match:
                            self._record("compare_instances", match, False, key=key)
                        r.record_sighting(
                            key,
                            frame,
                            reply.confidence,
                            reply.answer,
                            distinct=bool(match and match.verdict == "yes" and match.confidence >= 0.88),
                        )
                    elif (
                        monitor
                        and reply.verdict == "yes"
                        and not monitor.reported
                        and {pic.observation_id for pic in images} <= set(reply.evidence_frame_ids)
                    ):
                        if frame.observation_id not in monitor.observations:
                            monitor.observations.append(frame.observation_id)
                            monitor.observed_stage = r.active.stage
                            r.memory.remember(key, frame, reply.confidence, reply.answer)
                        if len(monitor.observations) >= 2:
                            monitor.reported = True
                            monitor.reported_stage = r.active.stage
                            monitor.reported_at = frame.sim_time_s
                            r.say(
                                reply.answer,
                                cause="monitor",
                                evidence_ids=monitor.observations.copy(),
                                report_id=monitor.id,
                            )
                            r.emit(
                                "monitor.reported",
                                key=key,
                                report_id=monitor.id,
                                observed_at=frame.sim_time_s,
                                frames=monitor.observations.copy(),
                            )
                    elif kind == "scene":
                        r.memory.remember(
                            "view-" + frame.observation_id, frame, reply.confidence, reply.answer
                        )
                        if change.stagnant >= 2 and reply.verdict == "yes" and self._last_topic != session:
                            r.say(
                                "连续画面变化很小。" + reply.answer,
                                cause="stalled",
                                evidence_ids=[frame.observation_id],
                            )
                            self._last_topic = session
                    r.save()

            self._pending = self.background.submit(run)
