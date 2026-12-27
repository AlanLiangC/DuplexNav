"""AmphionLive native delegation protocol and safe coalescing of speech turns."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from uuid import uuid4

import numpy as np
from scipy.signal import correlate

from brain.intents import classify
from contracts.messages import Command, Intent

SAMPLES = 1280
MIC_BYTES = 2 * SAMPLES
# A bounded turn is verified before it can control the robot. Avoid forcing
# the model to make an independent reply while the tool is still working.
DECODE = {
    "force_reply_after": 0,
    "force_result_after": 0.16,
    "force_yield_after": 0.32,
    "start_pad_bias": 0.0,
}
INSTRUCTIONS = """你是 DuplexNav 的中文语音助手，陪用户操作室内导航仿真机器人。
全部用简短自然的中文回答。用户在说话时让出话轮。你没有摄像头和运动权限。
对于导航、观察、回忆、查询或调整目标，调用 delegate，保留用户原话。新任务、查询和追加用 task，
插入或改道用 interrupt，明确取消用 cancel。否定命令和简单附和不改变任务。
收到 progress 表示系统正在处理。只有收到执行器回执后才可以说动作已生效。
绝不能从用户的描述推断当前位置、视野、到达或停稳，缺少证据时直接说还无法确认。
不得说出工具名，不要虚构任何动作，不要进行与导航无关的操作。"""


def greeting():
    return dict(
        type="session.start",
        mode="delegation",
        greeting=False,
        prompt_language="zh",
        base_prompt=False,
        playback_feedback=True,
        instructions=INSTRUCTIONS,
        decode=dict(DECODE),
    )


def tool_notice(text, *, done=False):
    value = "result done" if done else "progress"
    return dict(type="input.text", role="tool", text=value + "\n" + text[:580])


def spoken_notice(text: str):
    """Pin the native Talker to an actual result, keeping long text in the UI."""
    short = text.strip()
    if len(short) > 48 or re.search(r"[A-Za-z]{5,}", short):
        stage = re.match(r"当前第 (\d+)/(\d+) 阶段", short)
        if stage:
            short = f"正在执行第{stage[1]}个阶段，共{stage[2]}个。详情见任务图。"
        elif len(short) > 48:
            lead = re.split(r"(?<=[。！？])", short)[0]
            short = lead if 2 <= len(lead) <= 43 else "详细结果已显示在对话里。"
    # Never send user-controlled markup to the Thinker's tokenizer.
    safe = re.sub(r"[<>|]", "", short[:160])
    if not safe.strip():
        safe = "请查看对话记录。"
    return dict(tool_notice(safe, done=True), spoken=safe)


def receipt(event):
    data = event["payload"]
    kind = event["kind"]
    if kind == "command.accepted":
        if data.get("needs_vision"):
            return spoken_notice("正在查看画面。")
        if data["intent"] == "hold":
            # A separate motion.held event is the only confirmation of a pause.
            return (
                spoken_notice("收到，等待当前动作结束。") if data.get("state") == "HOLD_PENDING" else None
            )
        if data["intent"] == "end":
            return spoken_notice("已收到结束请求。")
        return spoken_notice(data.get("text") or "已收到指令。")
    if kind == "command.rejected":
        return spoken_notice("该请求已失效，没有执行。")
    if kind == "motion.held":
        return spoken_notice("已到动作边界，导航已暂停。")
    if kind == "dialogue.reply" and data.get("cause") in {
        "vision",
        "monitor",
        "stalled",
        "busy",
        "relocalize",
    }:
        if data.get("cause") in {"monitor", "vision"} and not data.get("evidence_ids"):
            if data.get("cause") == "monitor":
                return None
            return spoken_notice("当前没有可确认的图像证据。")
        return spoken_notice(data["text"])
    if kind == "task.activated":
        return tool_notice("导航阶段更新为 " + data["text"])
    if kind == "episode.ended":
        return spoken_notice("仿真已结束，结果请查看评分报告。")
    return None


def digest(state):
    current = next((t for t in state["tasks"] if t["id"] == state["active_id"]), None)
    goal = current["stages"][current["stage"]] if current else "当前无目标"
    return tool_notice(f"导航状态 {state['state']}。当前指令 {goal}。没有执行成功的结论。")


def normalize(text):
    return re.sub(r"[^\w\u4e00-\u9fff]", "", text.lower())


def similar(a, b):
    x, y = normalize(a), normalize(b)
    return bool(x and y) and (
        x == y or (min(len(x), len(y)) >= 4 and SequenceMatcher(None, x, y).ratio() >= 0.77)
    )


@dataclass(frozen=True)
class Delegation:
    kind: str
    text: str

    @classmethod
    def parse(cls, event):
        if event.get("type") != "tool_call" or event.get("name") != "delegate":
            return None
        args = event.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                return None
        if not isinstance(args, dict) or args.get("kind") not in {"task", "interrupt", "cancel"}:
            return None
        text = args.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000:
            return None
        return cls(args["kind"], text.strip())


class Turns:
    """Final ASR grounds each capability. A later duplicate delegate is an ACK.

    A partial transcription can stop sound immediately via yield. It never
    authorizes motion; incomplete negation is especially risky in Mandarin.
    """

    def __init__(self):
        self.session = uuid4().hex[:14]
        self.index = 0
        self.partial = ""
        self.pending = None
        self.last = None
        self.last_at = -1e9
        self.assistant = ""
        self.assistant_at = -1e9

    def route(self, event, *, now=None):
        now = time.monotonic() if now is None else now
        kind = event["type"]
        if kind == "reply.started":
            self.assistant = ""
        if kind == "reply.text":
            self.assistant = (self.assistant + event.get("delta", ""))[-500:]
            self.assistant_at = now
        if kind == "tool_call":
            delegate = Delegation.parse(event)
            if not delegate:
                return None, "tool_rejected"
            if (
                not self.partial
                and self.last
                and now - self.last_at < 8
                and similar(self.last, delegate.text)
            ):
                return None, "already_dispatched"
            self.pending = delegate, now
            return None, "waiting_for_final"
        if kind != "user.text":
            return None, None
        if not event.get("final"):
            self.partial = (self.partial + event.get("delta", ""))[-1500:]
            return None, None
        text = event.get("text", self.partial).strip()
        self.partial = ""
        proposal, self.pending = self.pending, None
        if not normalize(text):
            return None, "empty"
        if (
            self.assistant
            and now - self.assistant_at < 1.1
            and len(normalize(text)) >= 4
            and (similar(self.assistant, text) or normalize(text) in normalize(self.assistant))
        ):
            return None, "possible_echo"
        if self.last and now - self.last_at < 1.2 and similar(self.last, text):
            return None, "duplicate_caption"
        self.index += 1
        self.last, self.last_at = text, now
        cmd = Command(event_id=f"voice-{self.session}-{self.index}", kind="text", text=text[:1500])
        intent = classify(cmd)
        # Preserve the original utterance on an ambiguous or negated proposal.
        # A named interruption may refine "go to ..." into a temporary detour
        # only if explicitly spoken. Tool arguments cannot synthesize new goals.
        if proposal and now - proposal[1] < 6 and similar(text, proposal[0].text):
            candidate = proposal[0]
            if (
                intent.intent == Intent.REPLACE
                and candidate.kind == "interrupt"
                and re.search("暂时|临时|中途", text)
            ):
                cmd = cmd.model_copy(update={"kind": "interrupt"})
            return cmd, "delegate_confirmed"
        return cmd, "final_asr"


class EchoFilter:
    """Suppress strongly correlated speaker leakage. Never write PCM to disk."""

    def __init__(self):
        self.history = np.empty(0, np.float32)
        self.suppressed = 0
        self.until = 0.0

    def sent(self, pcm):
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        self.history = np.concatenate([self.history, x[::3]])[-32000:]
        self.until = time.monotonic() + 2.0

    def clean(self, pcm):
        if len(pcm) != MIC_BYTES:
            raise ValueError("expected exactly 80 ms of mono PCM16")
        if time.monotonic() > self.until or len(self.history) < SAMPLES:
            return pcm
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        x -= x.mean()
        norm = float(np.dot(x, x))
        if norm < 1e6:
            return pcm
        total = np.concatenate([[0.0], np.cumsum(self.history**2, dtype=np.float64)])
        energy = total[SAMPLES:] - total[:-SAMPLES]
        dot = correlate(self.history, x, mode="valid", method="fft")
        score = np.max(np.abs(dot) / np.sqrt(norm * np.maximum(energy, 1e6)))
        if score > 0.76:
            self.suppressed += 1
            return bytes(MIC_BYTES)
        return pcm


@dataclass
class Expected:
    text: str
    until: float
    sequence: int
    version: int


class ConfirmedSpeech:
    """Only release PCM for an exact receipt forced with the native 'spoken' field.

    Thinker may start an unscripted response before the tool returns. It has no
    motion state, so even short acknowledgements must pass the same check.
    """

    def __init__(self):
        self.expected: list[Expected] = []
        self.reset()

    def reset(self):
        self.text = ""
        self.authorized = None
        self.held = []
        self.dropped = False
        self.started = False

    def interrupt(self):
        self.expected.clear()
        self.reset()
        self.dropped = True

    def expect(self, message, sequence, version, *, now=None):
        stamp = time.monotonic() if now is None else now
        self.expected = [item for item in self.expected if item.until > stamp and item.version == version][
            -4:
        ]
        if message.get("spoken"):
            self.expected.append(Expected(message["spoken"], stamp + 12.0, sequence, version))

    def audio(self, payload: bytes):
        if self.dropped or not self.started:
            return False
        if self.authorized:
            return True
        # Reject sustained ungrounded audio even if no transcript is decoded.
        if len(self.held) >= 60:
            self.dropped = True
            self.held.clear()
        else:
            self.held.append(payload)
        return False

    def append(self, delta: str, *, now=None):
        if self.dropped or not self.started:
            return None
        self.text += delta
        stamp = time.monotonic() if now is None else now
        if self.authorized:
            if normalize(self.text) != normalize(self.authorized.text):
                self.interrupt()
            return None
        self.expected = [item for item in self.expected if item.until > stamp]
        utterance = normalize(self.text)
        for item in self.expected:
            if utterance and normalize(item.text) == utterance:
                self.expected.remove(item)
                self.authorized = item
                buffered, self.held = self.held, []
                return item, buffered
        if utterance and not any(normalize(item.text).startswith(utterance) for item in self.expected):
            self.dropped = True
            self.held.clear()
        return None
