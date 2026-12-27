"""Evidence in one episode. Motion requests are not odometry."""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from memory.journal import Journal, atomic
from nav.lightnav import Frame


@dataclass(frozen=True)
class Change:
    keyframe: bool
    difference: float
    stagnant: int


@dataclass(frozen=True)
class Selection:
    """The exact frames for one turn, in the order they were observed."""

    reason: str
    frames: tuple[Frame, ...]
    labels: tuple[str, ...]

    def question(self, text: str) -> str:
        if not self.frames or self.reason == "current":
            return text
        timing = "，".join(
            f"图{i}是{label}（第 {frame.sim_time_s:.1f} 秒）"
            for i, (label, frame) in enumerate(zip(self.labels, self.frames, strict=True), 1)
        )
        contrast = (
            "对比时指出具体物体和相对位置或大小的变化。变化很小时说明大致相同的可见物体，"
            "不要据此断定原地未动或两帧完全相同。"
            if len(self.frames) > 1
            else ""
        )
        return f"{timing}。只根据对应时刻的画面作答，证据不充分请说明。{contrast}用户的问题是「{text}」"


def _terms(text):
    """Short visual phrases in Chinese or whole words in English."""
    parts = re.findall(r"[\u4e00-\u9fff]+|[a-z]{3,}", text.casefold())
    words = set()
    for part in parts:
        if part.isascii():
            if part not in {
                "this",
                "that",
                "the",
                "what",
                "was",
                "there",
                "previous",
                "just",
                "now",
                "and",
                "did",
                "you",
                "see",
                "how",
                "look",
            }:
                words.add(part)
        else:
            words.update(part[i : i + 2] for i in range(len(part) - 1))
    return words - {
        "颜色",
        "什么",
        "看到",
        "刚才",
        "有没",
        "没有",
        "那张",
        "那个",
        "这个",
        "画面",
        "那里",
        "边的",
        "的是",
        "是否",
        "一个",
        "有一",
        "个是",
        "之前",
        "里面",
    }


def descriptor(frame: Frame) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(frame.jpeg, np.uint8), cv2.IMREAD_REDUCED_COLOR_4)
    if img is None:
        raise ValueError("SDK observation is not a decodable JPEG")
    return cv2.resize(img, (24, 18), interpolation=cv2.INTER_AREA).astype(np.float32) / 255


class EpisodeMemory:
    def __init__(self, journal: Journal):
        self.journal = journal
        self.home: Frame | None = None
        self.latest: Frame | None = None
        self.recent: deque[Frame] = deque(maxlen=64)
        self._recent_features: dict[str, np.ndarray] = {}
        self.keys: deque[Frame] = deque(maxlen=24)
        self.anchors: dict[str, Frame] = {}
        self._last_key = self._last_decision = None
        self.stagnant = 0
        self.entities: dict[str, dict] = {}
        self._seen: set[str] = set()
        self.last_change = Change(False, 0, 0)

    def observe(self, frame: Frame, *, decision: bool) -> Change:
        if frame.observation_id in self._seen:
            return self.last_change
        if self.latest is not None and (
            frame.sim_time_s < self.latest.sim_time_s or frame.step_id < self.latest.step_id
        ):
            raise ValueError("nonmonotonic observation")
        self._seen.add(frame.observation_id)
        self.latest = frame
        if len(self.recent) == self.recent.maxlen:
            self._recent_features.pop(self.recent[0].observation_id, None)
        self.recent.append(frame)
        if self.home is None:
            self.home = frame
            self.pin(frame)
        desc = descriptor(frame)
        self._recent_features[frame.observation_id] = desc
        delta = 1.0 if self._last_key is None else float(np.abs(desc - self._last_key).mean())
        key = delta > 0.095 or not self.keys or frame.sim_time_s - self.keys[-1].sim_time_s > 6
        if decision:
            same = (
                self._last_decision is not None and float(np.abs(desc - self._last_decision).mean()) < 0.027
            )
            self.stagnant = self.stagnant + 1 if same else 0
            self._last_decision = desc
        if key:
            self._last_key = desc
            self.keys.append(frame)
        filename = f"frames/{frame.step_id:08d}.jpg" if decision or key else None
        if self.journal.path:
            if filename:
                atomic(self.journal.path / filename, frame.jpeg)
            atomic(self.journal.path / "latest.jpg", frame.jpeg)
        self.journal.sql(
            "INSERT INTO observations VALUES(?,?,?,?,?,?)",
            frame.observation_id,
            frame.step_id,
            frame.sim_time_s,
            filename,
            int(key),
            frame.pitch_deg,
        )
        self.last_change = Change(key, delta, self.stagnant)
        return self.last_change

    def pin(self, frame: Frame | None) -> str | None:
        if not frame:
            return None
        identity = frame.observation_id
        if identity not in self.anchors:
            self.anchors[identity] = frame
            if self.journal.path:
                name = f"frames/{frame.step_id:08d}.jpg"
                if not (self.journal.path / name).exists():
                    atomic(self.journal.path / name, frame.jpeg)
                self.journal.sql("UPDATE observations SET frame=? WHERE id=?", name, identity)
        return identity

    def changed_view(self, reference_id: str, current: Frame) -> bool:
        """A copied image with a fresh ID cannot corroborate a visual report."""
        previous = self.anchors.get(reference_id)
        return bool(
            previous
            and current.step_id > previous.step_id
            and np.abs(descriptor(previous) - descriptor(current)).mean() >= 0.027
        )

    def corroborating(self, reference_id: str, after_step: int) -> Frame | None:
        """Look for one different viewpoint sampled during a slow visual call.

        The first follow-up uses a short temporal baseline. Later attempts
        use the latest frame only, avoiding an unbounded inference backlog.
        """
        first = self.anchors.get(reference_id)
        if not first or not self.latest or self.latest.step_id <= after_step:
            return None
        if after_step <= first.step_id:
            choices = sorted(
                (f for f in self.recent if 0.8 <= f.sim_time_s - first.sim_time_s <= 2.5),
                key=lambda f: abs(f.sim_time_s - first.sim_time_s - 1.5),
            )
            baseline = self._recent_features.get(reference_id)
            if baseline is None:
                baseline = descriptor(first)
            for candidate in choices:
                diff = np.abs(baseline - self._recent_features[candidate.observation_id]).mean()
                if diff >= 0.027:
                    return candidate
        return self.latest if self.changed_view(reference_id, self.latest) else None

    def match(self, anchor: str | None) -> str:
        # Same view is evidence for a short continuation, never a metric pose.
        if anchor not in self.anchors or self.latest is None:
            return "unknown"
        previous = self.anchors[anchor]
        diff = float(np.abs(descriptor(previous) - descriptor(self.latest)).mean())
        return "similar_view" if diff < 0.045 else "relocalize"

    def select(self, text: str, *, resume=None, stage=None, cited=None) -> Selection:
        """Choose earlier evidence only when requested. Never substitute a current
        or starting view for an unavailable interruption or earlier reference.
        """
        q = text.casefold()
        frame, reason, label = self.latest, "current", "当前画面"
        if re.search(r"起点|出发|一开始|最初|开始的地方|\b(?:start(?:ed|ing)?|origin|initial view)\b", q):
            frame, reason, label = self.home, "home", "本局起点"
        elif re.search(
            r"中断|暂停时|停下时|插话时|改道前|暂停前|打断|interruption|when (?:we|you) paused", q
        ):
            frame, reason, label = self.anchors.get(resume), "resume", "上次中断位置"
        elif re.search(r"上一(?:个)?(?:阶段|目标|任务)|上一个点|previous (?:step|goal|stage)", q):
            frame, reason, label = self.anchors.get(stage), "stage", "上一阶段的停靠候选点"
        elif re.search(r"你.*(?:说的|提到|说过|提过|说有|汇报)|刚才说|you (?:said|mentioned|reported)", q):
            frame, reason, label = self.anchors.get(cited), "cited", "上次回答所引用的画面"
        elif re.search(
            r"刚才|刚刚|先前|之前|上一(?:帧|张)|方才|earlier|just now|previous (?:frame|view)", q
        ):
            reason, label = "previous", "较早的关键帧"
            end = self.latest.step_id if self.latest else -1
            if re.search(r"上一帧|previous frame", q):
                frame = next((f for f in reversed(self.recent) if f.step_id < end), None)
                label = "上一帧"
            else:
                words = _terms(q)
                candidates = []
                for entry in self.entities.values():
                    overlap = words & _terms(entry["details"])
                    if not overlap or entry["confidence"] < 0.7:
                        continue
                    for key in reversed(entry["evidence_ids"]):
                        old = self.anchors.get(key)
                        if old and old.step_id < end:
                            candidates.append((len(overlap), old.step_id, old))
                            break
                if candidates:
                    frame = max(candidates, key=lambda c: c[:2])[2]
                    label, reason = "先前的相关观测", "entity"
                else:
                    frame = next((f for f in reversed(self.keys) if f.step_id < end), None)
                    if frame is None:
                        frame = next((f for f in reversed(self.recent) if f.step_id < end), None)
                        label = "之前的观测"
        if frame is None:
            return Selection(reason, (), ())
        compare = re.search(
            r"对比|比较|现在|当前|有变化|相同|一样|不同|区别|还在|now|compare|same|changed", q
        )
        if reason != "current" and self.latest and self.latest.step_id > frame.step_id and compare:
            return Selection(reason, (frame, self.latest), (label, "当前画面"))
        return Selection(reason, (frame,), (label,))

    def remember(self, key: str, frame: Frame, confidence: float, details: str) -> dict:
        if frame.observation_id not in self._seen:
            raise ValueError("evidence outside episode")
        self.pin(frame)
        obj = self.entities.setdefault(key, dict(first_seen=frame.observation_id, evidence_ids=[]))
        if frame.observation_id not in obj["evidence_ids"]:
            obj["evidence_ids"].append(frame.observation_id)
        obj.update(last_seen=frame.observation_id, confidence=confidence, details=details)
        self.journal.sql(
            "INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,NULL)",
            key,
            obj["first_seen"],
            obj["last_seen"],
            confidence,
            json.dumps(obj["evidence_ids"]),
        )
        return obj
