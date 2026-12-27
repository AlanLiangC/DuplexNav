import asyncio
import json
import wave
from hashlib import sha256

import numpy as np
import pytest

from brain.amphion import (
    MIC_BYTES,
    ConfirmedSpeech,
    Delegation,
    EchoFilter,
    Turns,
    digest,
    greeting,
    receipt,
    spoken_notice,
)
from brain.intents import classify
from gateway.store import read_audio
from gateway.voice import relay
from memory.journal import save
from scripts.speech_lab import prepare


def sent(text, final=True):
    return dict(type="user.text", final=final, **({"text": text} if final else {"delta": text}))


def test_text_must_be_authoritative_and_final():
    turns = Turns()
    assert turns.route(sent("停", False), now=1) == (None, None)
    tool = dict(type="tool_call", name="delegate", arguments={"kind": "cancel", "text": "停"})
    assert turns.route(tool, now=1.01) == (None, "waiting_for_final")
    cmd, via = turns.route(sent("先别停。"), now=1.4)
    assert via == "final_asr" and classify(cmd).intent == "ack"
    assert turns.route(sent("先别停"), now=2) == (None, "duplicate_caption")
    assert turns.route(sent("……"), now=2.3) == (None, "empty")
    safe = dict(type="tool_call", name="delegate", arguments='{"kind":"task","text":"停一下。"}')
    assert turns.route(safe, now=3) == (None, "waiting_for_final")
    cmd2, via = turns.route(sent("停一下"), now=3.6)
    assert via == "delegate_confirmed" and classify(cmd2).intent == "hold"
    assert cmd.event_id != cmd2.event_id
    assert turns.route(safe, now=3.9) == (None, "already_dispatched")
    expired = Turns()
    expired.route(tool, now=0)
    assert expired.route(sent("停"), now=7)[1] == "final_asr"


@pytest.mark.parametrize(
    "tool",
    [
        {"name": "cancel", "arguments": {}},
        {"name": "delegate", "arguments": "{"},
        {"name": "delegate", "arguments": {"text": "command", "kind": "execute"}},
        {"name": "delegate", "arguments": {"text": " ", "kind": "task"}},
        {"name": "delegate", "arguments": []},
    ],
)
def test_untrusted_tool_call(tool):
    event = dict(type="tool_call", **tool)
    assert Delegation.parse(event) is None
    assert Turns().route(event) == (None, "tool_rejected")


def test_echo_and_barge_in_are_distinct():
    turns = Turns()
    turns.route({"type": "reply.started"}, now=0)
    turns.route({"type": "reply.text", "delta": "已到动作边界，导航已暂停。"}, now=1)
    assert turns.route(sent("导航已暂停"), now=1.23) == (None, "possible_echo")
    assert classify(turns.route(sent("嗯，继续"), now=1.3)[0]).intent == "resume"
    assert turns.route(sent("导航已暂停"), now=3.4)[1] == "final_asr"
    rng = np.random.default_rng(23)
    audio = rng.integers(-5000, 5000, size=6500, dtype="<i2")
    echo = EchoFilter()
    echo.sent(np.repeat(audio, 3).tobytes())
    leaked = (audio[-1420:-140] * 0.37).astype("<i2").tobytes()
    assert echo.clean(leaked) == bytes(MIC_BYTES)
    speech = rng.integers(-4000, 4000, size=MIC_BYTES // 2, dtype="<i2").tobytes()
    assert echo.clean(speech) == speech and echo.suppressed == 1
    with pytest.raises(ValueError):
        echo.clean(leaked[:2])


def test_only_verified_receipts_can_speak():
    gate = ConfirmedSpeech()
    assert not gate.audio(b"early")
    gate.expect(spoken_notice("收到。"), 42, 3, now=10)
    gate.started = True
    assert gate.append("已经到达", now=11) is None
    assert not gate.audio(b"wrong")
    gate.reset()
    gate.started = True
    assert not gate.audio(b"buffered")
    assert gate.append("收", now=11) is None
    expected, cache = gate.append("到", now=11)
    assert cache == [b"buffered"] and expected.sequence == 42
    assert gate.audio(b"approved")
    gate.append("。", now=11)
    assert gate.audio(b"next")
    gate.append("已安全停止", now=11)
    assert not gate.audio(b"after change")
    assert gate.authorized is None
    assert gate.expected == []


def test_receipts_expire_on_timer_goal_change_and_interruption():
    gate = ConfirmedSpeech()
    for n in range(11):
        gate.expect(spoken_notice("确认"), n, 3, now=1)
    assert len(gate.expected) <= 5
    gate.expect(spoken_notice("新目标。"), 12, 4, now=1)
    assert all(x.version == 4 for x in gate.expected)
    gate.started = True
    assert not gate.append("新目标", now=14)
    gate.reset()
    gate.expect(spoken_notice("已暂停。"), 13, 4, now=15)
    gate.interrupt()
    assert not gate.append("已暂停", now=15.1)
    gate.reset()
    gate.started = True
    for _ in range(100):
        assert not gate.audio(b"uncredited")
    assert gate.dropped and not gate.held


def test_progress_cannot_confirm_motion_or_unseen_evidence(runtime):
    assert greeting()["mode"] == "delegation"
    assert "spoken" not in digest(runtime.snapshot())

    def message(kind, **payload):
        return receipt(dict(kind=kind, payload=payload))

    waiting = message("command.accepted", intent="hold", state="HOLD_PENDING")
    assert "等待" in waiting["spoken"] and "已暂停" not in waiting["spoken"]
    assert "已暂停" in message("motion.held")["spoken"]
    assert message("dialogue.reply", cause="monitor", text="收到") is None
    assert "没有" in message("dialogue.reply", cause="vision", text="已到床边")["spoken"]
    assert (
        message("dialogue.reply", cause="vision", text="门是白色的。", evidence_ids=["1"])["spoken"]
        == "门是白色的。"
    )
    assert "<" not in spoken_notice("<|test|>")["spoken"]


def test_audio_tail_keeps_complete_events_and_independent_cursor(tmp_path):
    file = tmp_path / "audio.jsonl"
    file.write_bytes(b'{"kind":"stats"}\n{"kind":"speech.begin","span":1}\n{"kind":')
    offset, items = read_audio(file, 0)
    assert items == [dict(kind="speech.begin", span=1)]
    with file.open("ab") as log:
        log.write(b'"speech.end"}\n')
    final, items = read_audio(file, offset)
    assert items == [dict(kind="speech.end")]
    assert final == file.stat().st_size


def test_only_matched_pcm_recordings_can_enter_replay(tmp_path):
    file = tmp_path / "c.wav"
    with wave.open(str(file), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        w.writeframes(bytes(MIC_BYTES + 2))
    clip = dict(filename="c.wav", text="停", intent="hold", sha256=sha256(file.read_bytes()).hexdigest())
    save(tmp_path / "index.json", {"utterances": {"c": clip}})
    plan = [{"command": {"text": "停", "event_id": "c"}, "expect": "hold"}]
    assert len(prepare(tmp_path, plan)[0][1]) == 2
    file.write_bytes(b"altered")
    with pytest.raises(ValueError, match="checksum"):
        prepare(tmp_path, plan)


class Endpoint:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.sent = []
        self.sent_event = asyncio.Event()

    async def send(self, data):
        self.sent.append(data if isinstance(data, bytes) else json.loads(data))
        self.sent_event.set()

    async def send_json(self, msg):
        self.sent.append(msg)
        self.sent_event.set()

    async def until(self, predicate):
        async with asyncio.timeout(3):
            while not predicate(self.sent):
                self.sent_event.clear()
                await self.sent_event.wait()

    async def send_bytes(self, data):
        self.sent.append(data)

    async def receive(self):
        return await self.queue.get()

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.queue.get())

    def inject(self, **event):
        self.queue.put_nowait(event)


@pytest.mark.asyncio
async def test_late_final_is_ignored_and_pcm_not_persisted(tmp_path, runtime):
    class Controller:
        commands = []
        dispatched = asyncio.Event()

        def owned(self, *_):
            return True

        async def enqueue(self, root, cmd, **kwargs):
            self.commands.append(cmd)
            self.dispatched.set()
            return {"type": "queued", "event_id": cmd.event_id}

    manager = Controller()
    root, attempt = tmp_path, tmp_path / "attempt"
    attempt.mkdir()
    save(root / "status.json", dict(status="running"))
    save(attempt / "state.json", runtime.snapshot())
    browser, native, asr = Endpoint(), Endpoint(), Endpoint()
    stream = asyncio.create_task(relay(browser, native, asr, manager, root, attempt, "owner", lambda: True))
    pcm = b"\x02\x01" * (MIC_BYTES // 2)
    browser.inject(type="websocket.receive", bytes=pcm)
    native.inject(type="user.text", final=True, text="取消")
    asr.inject(type="speech.begin", span=1)
    asr.inject(type="speech.begin", span=2)
    asr.inject(type="speech.final", span=1, text="取消")
    asr.inject(type="speech.final", span=2, text="先别停")
    async with asyncio.timeout(3):
        await asyncio.gather(manager.dispatched.wait(), asr.sent_event.wait())
    browser.inject(type="websocket.disconnect")
    await asyncio.wait_for(stream, 2)
    assert asr.sent == [pcm] and pcm in native.sent
    assert [classify(c).intent for c in manager.commands] == ["ack"]
    trace = (attempt / "audio-events.jsonl").read_text()
    assert "newer_span" in trace and "取消" not in trace
    assert pcm not in (attempt / "audio-events.jsonl").read_bytes()
    assert set(x.name for x in attempt.iterdir()) == {"audio-events.jsonl", "state.json"}


@pytest.mark.asyncio
async def test_pending_speech_is_superseded_at_same_version(tmp_path, runtime):
    class Controller:
        def owned(self, *_):
            return True

    root, attempt = tmp_path, tmp_path / "attempt"
    attempt.mkdir()
    save(root / "status.json", dict(status="running"))
    initial = dict(runtime.snapshot(), state="HOLD_PENDING")
    save(attempt / "state.json", initial)
    browser, native, asr = Endpoint(), Endpoint(), Endpoint()
    task = asyncio.create_task(
        relay(browser, native, asr, Controller(), root, attempt, "owner", lambda: True)
    )
    await asyncio.wait_for(native.sent_event.wait(), 3)
    seq, version = initial["seq"], initial["goal_version"]

    def emit(step, kind, **payload):
        with (attempt / "events.jsonl").open("a") as f:
            print(
                json.dumps(dict(seq=seq + step, kind=kind, goal_version=version, payload=payload)), file=f
            )

    emit(1, "command.accepted", intent="hold", state="HOLD_PENDING")
    await native.until(lambda sent: len(sent) >= 2)
    save(attempt / "state.json", dict(initial, state="HELD"))
    emit(2, "motion.held", boundary=True)
    await native.until(lambda sent: len(sent) >= 3)
    for reply in native.sent[1:]:
        native.inject(type="reply.started")
        native.inject(type="reply.text", delta=reply["spoken"])
        native.inject(type="reply.done")
    await browser.until(lambda sent: any(m.get("type") == "reply.done" for m in sent))
    browser.inject(type="websocket.disconnect")
    await asyncio.wait_for(task, 2)
    assert any(m.get("reason") == "hold_reached" for m in browser.sent)
    assert [m["delta"] for m in browser.sent if m["type"] == "reply.text"] == ["已到动作边界，导航已暂停。"]


def test_short_utterance_vote_retains_negations_and_never_synthesizes_commands():
    from brain.transcript import consensus, windows

    samples = np.arange(12800, dtype="f")
    audio = windows(samples)
    assert len(audio) == 3 and np.array_equal(audio[2][3200:-3200], samples)
    assert len(windows(np.zeros(48500))) == 1
    assert consensus(["嗯，谢谢。", "嗯继续", "嗯，继续。"]) == "嗯继续"
    assert consensus(["谢谢。", "嗯，继续。", "谢谢！"]) == "谢谢。"
    assert consensus(["先别停。", "停。", "停！"]) == ""
    assert consensus(["", "嗯", "继续"]) == ""
    assert consensus(["你看到茶几了吗？"]) == "你看到茶几了吗？"
