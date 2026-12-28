"""Single writer for navigation authority, commands, progress and model callbacks."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from threading import Condition, RLock
from uuid import uuid4

from brain.intents import classify, plan_stages
from brain.references import resolve, subject
from contracts.messages import Command, Intent
from memory.episode import EpisodeMemory
from memory.journal import Journal
from nav.lightnav import Frame


@dataclass(slots=True)
class Task:
    instruction: str
    stages: tuple[str, ...]
    parent: str | None = None
    state: str = "active"
    id: str = field(default_factory=lambda: uuid4().hex[:10])
    stage: int = 0
    resume_anchor: str | None = None
    evidence: list[str] = field(default_factory=list)
    resumed: bool = False
    relocation: str | None = None
    report_id: str | None = None
    reference_frames: list[str] = field(default_factory=list)
    review: str | None = None
    review_anchor: str | None = None
    review_distance_m: float | None = None

    @property
    def goal(self):
        return self.stages[self.stage]


@dataclass(frozen=True, slots=True)
class Ticket:
    episode_epoch: int
    goal_version: int
    session_id: str
    source_observation_id: str
    task_id: str
    instruction: str


@dataclass
class Monitor:
    text: str
    owner: str
    since_s: float
    observations: list[str] = field(default_factory=list)
    reported: bool = False
    until_s: float = 600
    expired: bool = False
    id: str = field(default_factory=lambda: uuid4().hex[:16])
    subject: str | None = None
    reported_stage: int | None = None
    reported_at: float | None = None
    visited: bool = False
    previous_check: int = -1
    observed_stage: int | None = None


class Runtime:
    """The only path to motion is commit(). GPU work always runs outside gate."""

    def __init__(
        self, instruction: str, journal: Journal, *, supervise: bool = True, explicit_visits: bool = True
    ):
        self.gate = Condition(RLock())
        self.journal = journal
        self.epoch = journal.epoch
        self.memory = EpisodeMemory(journal)
        self.supervise = supervise
        self.explicit_visits = explicit_visits
        self.goal_version = 1
        self.dialogue_revision = 0
        self.session_id = uuid4().hex
        self.tasks: list[Task] = []
        self.active = self._new(instruction)
        self.stack: list[Task] = []
        self.queue: list[Task] = []
        self.monitors: dict[str, Monitor] = {}
        self.sightings: dict[str, list[str]] = {}
        self.state = "RUNNING"
        self.receipts: dict[str, dict] = {}
        self.dialogue: list[dict] = []
        self.boundary: Frame | None = None
        self.in_flight: dict | None = None
        self.hold_since = None
        self.decision = 0
        self.submitted = 0
        self.walks = 0
        self.last_action = self.last_prediction = None
        self.last_leg: tuple[Frame, Frame, dict, str] | None = None
        self.recent_legs = deque(maxlen=6)
        self.reason = None
        self.emit("episode.started", instruction=instruction)
        self.save()

    def _new(self, instruction: str, parent=None, state="active"):
        stages = (
            plan_stages(instruction, explicit_visits=self.explicit_visits)
            if self.supervise
            else (instruction,)
        )
        item = Task(instruction, stages, parent=parent, state=state)
        self.tasks.append(item)
        return item

    def emit(self, kind, **payload):
        with self.gate:
            return self.journal.emit(
                kind, payload, version=self.goal_version, session=self.session_id, frame=self.memory.latest
            )

    def record_sighting(self, key, frame, confidence, answer, *, near=False, distinct=False):
        """Conservative visual clusters. Additional frames alone never add an object."""
        with self.gate:
            group = self.sightings.setdefault(key, [])
            novel = not group or (distinct and len(group) < 3)
            if novel:
                group.append(f"{key}-{len(group) + 1}")
            identity = group[-1]
            entity = self.memory.remember(identity, frame, confidence, answer)
            entity["near"] = bool(entity.get("near") or near)
            self.emit(
                "instance.observed",
                key=identity,
                novel=novel,
                frame=frame.observation_id,
                status="visually_near" if near else "candidate",
                count_is_lower_bound=True,
            )

    def snapshot(self):
        with self.gate:
            m = self.memory
            return dict(
                run_id=self.journal.run_id,
                epoch=self.epoch,
                seq=self.journal.seq,
                goal_version=self.goal_version,
                session_id=self.session_id,
                state=self.state,
                reason=self.reason,
                dialogue_revision=self.dialogue_revision,
                active_id=self.active.id if self.active else None,
                tasks=[asdict(t) for t in self.tasks],
                monitors={k: asdict(v) for k, v in self.monitors.items()},
                sightings={
                    key: m.entities[key].copy() for group in self.sightings.values() for key in group
                },
                decision=self.decision,
                submitted=self.submitted,
                in_flight=self.in_flight,
                last_action=self.last_action,
                prediction=self.last_prediction,
                home_anchor=m.home.observation_id if m.home else None,
                resume_anchor=self.active.resume_anchor if self.active else None,
                step_id=m.latest.step_id if m.latest else None,
                decision_step=self.boundary.step_id if self.boundary else None,
                sim_time_s=m.latest.sim_time_s if m.latest else None,
                pitch_deg=m.latest.pitch_deg if m.latest else None,
                held_since_ms=self.hold_since,
                dialogue=self.dialogue[-36:],
            )

    def save(self):
        with self.gate:
            self.journal.snapshot(self.snapshot())
            self.gate.notify_all()

    def observe(self, frame: Frame, *, decision: bool, feedback=None, terminal: bool = False):
        with self.gate:
            if self.state in {"ENDED", "FAILED"}:
                return
            change = self.memory.observe(frame, decision=decision or terminal)
            for key, monitor in self.monitors.items():
                if not monitor.expired and frame.sim_time_s - monitor.since_s >= monitor.until_s:
                    monitor.expired = True
                    self.emit("monitor.expired", key=key, observations=monitor.observations.copy())
            if decision or terminal:
                if self.in_flight:
                    old = self.in_flight
                    status = feedback or frame.previous_status or "unknown"
                    self.in_flight = None
                    if self.boundary is not None and isinstance(self.last_action, dict):
                        self.last_leg = (self.boundary, frame, self.last_action, status)
                        self.recent_legs.append(self.last_leg)
                    self.emit(
                        "action.completed",
                        status=status,
                        action_seq=old["seq"],
                        submitted_version=old["version"],
                        action_id=old.get("action_id"),
                    )
                    self.journal.sql(
                        "INSERT OR REPLACE INTO route_edges VALUES(?,?,?,?)",
                        old["source"],
                        frame.observation_id,
                        old["seq"],
                        status,
                    )
                self.boundary = frame
                if terminal:
                    # A discrete evaluator returns the final pose without requesting another action.
                    self.emit("observation.terminal")
                    self.save()
                    return
                self.decision += 1
                self.emit(
                    "observation.decision",
                    decision=self.decision,
                    pitch_deg=frame.pitch_deg,
                    keyframe=change.keyframe,
                    stagnant=change.stagnant,
                )
                if self.state == "HOLD_PENDING":
                    self._held()
                if self.active and self.active.relocation == "pending":
                    self._relocate(self.active)
            elif change.keyframe:
                self.emit("observation.keyframe", difference=round(change.difference, 4))
            self.save()

    def _invalidate(self, *, reset: bool = True):
        self.goal_version += 1
        if reset:
            self.session_id = uuid4().hex
        self.last_prediction = None

    def _held(self):
        self.state = "HELD"
        self.hold_since = int(time.time() * 1000)
        self.emit("motion.held", boundary=True)
        self.say("已到动作边界，暂停提交新动作。", cause="hold")

    def _hold(self):
        if self.state in {"HELD", "HOLD_PENDING"}:
            return
        if self.active:
            self.active.state = "paused"
            self.active.resume_anchor = self.memory.pin(self.memory.latest)
        self._invalidate(reset=False)
        self.state = "HOLD_PENDING"
        self.emit("motion.hold_requested", residual=bool(self.in_flight))
        if not self.in_flight and self.boundary:
            self._held()

    def _relocate(self, task):
        task.relocation = self.memory.match(task.resume_anchor)
        self.emit(
            "task.relocation",
            task_id=task.id,
            result=task.relocation,
            anchor=task.resume_anchor,
            home_anchor=self.memory.home.observation_id if self.memory.home else None,
        )

    def _activate(self, task: Task, *, resume=False, reset=True):
        self._invalidate(reset=reset)
        self.state, self.active, self.hold_since = "RUNNING", task, None
        task.state = "active"
        if resume:
            task.resumed = True
            if self.in_flight:
                task.relocation = "pending"
            else:
                self._relocate(task)
        self.emit(
            "task.resumed" if resume else "task.activated",
            task_id=task.id,
            stage=task.stage,
            text=task.goal,
            resume_anchor=task.resume_anchor,
        )

    def _next(self):
        if self.stack:
            self._activate(self.stack.pop(), resume=True)
        elif self.queue:
            self._activate(self.queue.pop(0))
        else:
            self._invalidate()
            self.active = None
            self.state = "IDLE"
            self.hold_since = int(time.time() * 1000)

    def say(self, text: str, *, cause: str, evidence_ids=None, report_id=None):
        with self.gate:
            message = dict(role="assistant", text=text, cause=cause, evidence_ids=evidence_ids or [])
            if report_id is not None:
                message.update(report_id=report_id)
            self.dialogue.append(message)
            self.emit("dialogue.reply", **message)

    def command(self, command: Command, *, source="text", received_ns=None) -> dict:
        with self.gate:
            identity = command.event_id
            if identity in self.receipts:
                return self.receipts[identity]
            if (
                self.state in {"ENDED", "FAILED", "ENDING", "STOPPING"}
                or command.epoch not in (None, self.epoch)
                or command.goal_version not in (None, self.goal_version)
            ):
                result = dict(event_id=identity, accepted=False, reason="expired_or_terminal")
                self.receipts[identity] = result
                self.emit("command.rejected", **result)
                return result
            d = classify(command)
            intent, text = d.intent, d.text
            reference = resolve(self, command.report_id) if d.reference else None
            visit = reference.monitor if reference else None
            self.dialogue_revision += 1
            self.dialogue.append(dict(role="user", text=command.text or intent.value, source=source))
            self.emit(
                "command.received",
                event_id=identity,
                text=command.text,
                source=source,
                received_ns=received_ns or time.monotonic_ns(),
            )
            answer, evidence, report_id = "", [], None
            if reference and not visit:
                intent = Intent.QUERY
                answer = reference.explanation
                self.emit("reference.unresolved", text=answer, report_id=command.report_id)
            elif intent == Intent.HOLD:
                self._hold()
                if self.in_flight:
                    answer = "已收到暂停请求，等待当前动作结束。"
                if d.clarify:
                    if "回" in text or "返" in text or "back" in text.casefold():
                        answer += "要回到起点、上一个位置，还是原任务？"
                    else:
                        answer += "准备好后请说“继续”，也可以告诉我新的目标。"
            elif intent == Intent.RESUME:
                if self.active and self.state in {"HELD", "HOLD_PENDING"}:
                    self._activate(self.active, resume=True, reset=False)
                    answer = "已恢复当前任务。"
                elif self.stack:
                    if self.active:
                        self.active.state = "cancelled"
                    self._activate(self.stack.pop(), resume=True)
                    answer = "已恢复原任务，保留之前的阶段和起点。"
                elif self.active:
                    answer = "当前任务正在继续。"
                else:
                    answer = "没有可恢复的任务。"
            elif intent in {Intent.REPLACE, Intent.INTERRUPT}:
                if visit:
                    text = f"去{visit.subject}旁边看看"
                parent = None
                if intent == Intent.INTERRUPT and self.active:
                    self.active.state = "suspended"
                    self.active.resume_anchor = self.memory.pin(self.memory.latest)
                    self.stack.append(self.active)
                    parent = self.active.id
                elif intent == Intent.REPLACE:
                    for task in self.tasks:
                        if task.state not in {"completed", "cancelled"}:
                            task.state = "cancelled"
                    self.stack.clear()
                    self.queue.clear()
                    self.monitors.clear()
                new = self._new(text, parent)
                if visit:
                    visit.visited = True
                    new.report_id = visit.id
                    new.reference_frames = visit.observations.copy()
                    new.review = "pending"
                    evidence = visit.observations.copy()
                    self.emit(
                        "reference.resolved",
                        report_id=visit.id,
                        task_id=new.id,
                        evidence_ids=evidence,
                        text=text,
                    )
                self._activate(new)
                answer = "已保存进度，插入临时任务。" if parent else "已更新目标。"
                if visit:
                    answer = f"已保存进度，先去{visit.subject}旁边看看。"
                if self.in_flight:
                    answer += "将在下一个动作边界切换。"
            elif intent == Intent.APPEND:
                if self.active:
                    parent = self.queue[-1] if self.queue else self.active
                    self.queue.append(self._new(text, parent.id, "queued"))
                    answer = "已追加，当前任务继续。"
                else:
                    self._activate(self._new(text))
                    answer = "开始执行新任务。"
            elif intent == Intent.MONITOR:
                if self.active:
                    now = self.memory.latest.sim_time_s if self.memory.latest else 0
                    key = self.active.id + ":" + text.casefold()
                    existing = self.monitors.get(key)
                    if existing is None or existing.expired:
                        self.monitors[key] = Monitor(text, self.active.id, now, subject=subject(text))
                    if existing and existing.reported and not existing.expired:
                        answer = "这项观察已经汇报过了。"
                        evidence = existing.observations.copy()
                        report_id = existing.id
                    else:
                        answer = "会沿途观察，有图像证据再汇报。"
                else:
                    answer = "当前没有可关联的任务。"
            elif intent == Intent.CANCEL:
                if self.active:
                    self.active.state = "cancelled"
                    self.emit("task.cancelled", task_id=self.active.id, residual=bool(self.in_flight))
                    self._next()
                answer = "已取消当前任务。" + ("等待在途动作结束。" if self.in_flight else "")
            elif intent == Intent.END:
                self._invalidate()
                for task in self.tasks:
                    if task.state not in {"completed", "cancelled"}:
                        task.state = "cancelled"
                self.active = None
                self.state = "ENDING"
                self.reason = "user_end"
                answer = "已收到结束请求。"
            elif intent == Intent.ACK:
                answer = "收到，保持当前任务状态。"
            elif intent == Intent.QUERY:
                import re

                detail = re.search(
                    r"颜色|什么样|看见|看到|画面|附近|旁边|左边|右边|哪个|有什|有没有|对比|不同|一样|区别|"
                    r"哪种|多[少大]|几个|还在|(?:是|有).+吗|colou?r|look like|visible|compare|next to|see\b",
                    text,
                    re.IGNORECASE,
                )
                if not detail and re.search(
                    r"起点|出发|开始的地方|\b(?:start(?:ed|ing)?|origin)\b", text, re.IGNORECASE
                ):
                    if self.memory.home:
                        evidence = [self.memory.home.observation_id]
                        answer = "记得，我保留了本局最早的观测作为起点。"
                    else:
                        answer = "还没有收到起点画面。"
                elif not detail and re.search(
                    r"目标|任务|去哪|进度|走到哪|状态|destination|goal|doing|going|status",
                    text,
                    re.IGNORECASE,
                ):
                    if self.active:
                        answer = f"当前第 {self.active.stage + 1}/{len(self.active.stages)} 阶段，{self.active.goal}"
                    else:
                        answer = "当前没有活动任务。"
                else:
                    self.emit(
                        "vision.requested", text=text, revision=self.dialogue_revision, event_id=identity
                    )
            if answer:
                self.say(answer, cause=intent.value, evidence_ids=evidence, report_id=report_id)
            result = dict(
                event_id=identity,
                intent=intent.value,
                accepted=True,
                state=self.state,
                goal_version=self.goal_version,
                revision=self.dialogue_revision,
                text=answer,
                needs_vision=intent == Intent.QUERY and not answer,
            )
            if reference and not visit:
                result["clarification"] = True
            self.receipts[identity] = result
            self.emit("command.accepted", **result)
            self.save()
            return result

    def ticket(self) -> Ticket | None:
        with self.gate:
            if self.state != "RUNNING" or self.in_flight or not self.active or not self.boundary:
                return None
            return Ticket(
                self.epoch,
                self.goal_version,
                self.session_id,
                self.boundary.observation_id,
                self.active.id,
                self.active.goal,
            )

    def current(self, ticket: Ticket) -> bool:
        return ticket is not None and self.ticket() == ticket

    def _discard(self, ticket: Ticket):
        self.emit("action.discarded", reason="stale_or_duplicate", ticket=asdict(ticket))
        self.save()
        return False

    def commit(self, ticket: Ticket, action: dict | str, submit: Callable, *, evidence=None) -> bool:
        """The callback performs the actual dispatch while gate is held.

        A staged stop may hand authority to a new task without issuing a terminal
        command. Return False when the caller must decide again at this boundary.
        """
        with self.gate:
            if not self.current(ticket):
                return self._discard(ticket)
            if action == "STOP" and self.active.report_id:
                t = self.active
                if (
                    evidence == "reference_matched"
                    and t.review_anchor == ticket.source_observation_id
                    and t.review_distance_m is not None
                    and t.review == "near"
                ):
                    t.review = "matched"
                else:
                    evidence = "reference_unconfirmed"
                    t.review = "visible" if t.review_anchor else "unconfirmed"
            if (
                action == "STOP"
                and self.stack
                and evidence in {"search_exhausted", "reference_unconfirmed"}
            ):
                t = self.active
                t.state = "cancelled"
                self.emit("stage.abandoned", task_id=t.id, stage=t.stage, reason=evidence)
                if t.review_anchor:
                    self.say(
                        "看到了与汇报相符的物体，但没能确认已靠近。已恢复之前的任务。",
                        cause="resume",
                        evidence_ids=[t.review_anchor],
                    )
                else:
                    self.say("没有确认临时目标，已恢复之前的任务。", cause="resume")
                self._next()
                self.save()
                return False
            if action == "STOP" and evidence == "search_exhausted":
                self.emit(
                    "stage.abandoned", task_id=self.active.id, stage=self.active.stage, reason=evidence
                )
                self.say("已达到本次搜索上限，未能确认目标，正在结束本局。", cause=evidence)
            elif action == "STOP":
                t = self.active
                anchor = self.memory.pin(self.boundary)
                t.evidence.append(anchor)
                self.emit(
                    "stage.stop_candidate", task_id=t.id, stage=t.stage, evidence=evidence, frame=anchor
                )
                if t.stage + 1 < len(t.stages):
                    t.stage += 1
                    self._activate(t)
                    self.save()
                    return False
                if self.stack or self.queue:
                    t.state = "completed"
                    self.emit("task.predicted_complete", task_id=t.id)
                    if t.report_id and self.stack:
                        self.say(
                            f"近景与观察记录相符，单目估距约 {t.review_distance_m:.1f} 米。已恢复之前的任务。",
                            cause="resume",
                            evidence_ids=[anchor],
                        )
                    self._next()
                    self.save()
                    return False
            # No inference, user callback or re-entrant websocket processing here.
            ack = submit(action) or {}
            self.last_action = action
            self.submitted += 1
            if isinstance(action, dict) and action.get("parameters", {}).get("points"):
                self.walks += 1
            event = self.emit(
                "action.submitted",
                action=action,
                index=self.submitted,
                ticket=asdict(ticket),
                cause=evidence,
                source=ticket.source_observation_id,
                action_id=ack.get("action_id"),
            )
            if action == "STOP":
                self.state = "STOPPING"
                self.active.state = "stop_requested"
            else:
                self.in_flight = dict(
                    seq=event.seq,
                    source=ticket.source_observation_id,
                    version=ticket.goal_version,
                    action_id=ack.get("action_id"),
                )
            self.save()
            return True

    def finish(self, reason: str, *, failed=False):
        with self.gate:
            if self.state in {"FAILED", "ENDED"}:
                return
            self.reason = reason
            self._invalidate()
            self.state = "FAILED" if failed else "ENDED"
            if self.active and self.active.state in {"active", "paused", "stop_requested"}:
                self.active.state = "ended"
            self.emit("episode.ended", reason=reason, failed=failed, unconfirmed_action=self.in_flight)
            self.save()
