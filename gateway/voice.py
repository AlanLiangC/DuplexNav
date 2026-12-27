"""Authenticated PCM relay. No raw audio archives or user-controlled tool schema."""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from brain.amphion import ConfirmedSpeech, EchoFilter, Turns, digest, greeting, receipt
from contracts.messages import Mode
from gateway.access import controller
from gateway.channel import together
from gateway.manager import Manager
from gateway.services import service_url
from gateway.store import current, manifest, read_since
from memory.journal import load


async def serve_audio(ws: WebSocket, manager: Manager, root, user, authorize):
    await ws.accept()
    joined = False
    try:
        hello = await asyncio.wait_for(ws.receive_json(), 6)
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            raise ValueError("invalid handshake")
        identity = controller(user, hello.get("tab", ""))
        manager.check(root, identity)
        if root.parent.name != Mode.LAB:
            raise HTTPException(403, "语音控制只用于交互实验")
        if manager.audio:
            raise HTTPException(409, "语音会话已占用")
        n = manifest(root)["spec"]["episode_ids"][0]
        attempt, _ = current(root, n)
        if not attempt or not (attempt / "state.json").is_file():
            raise HTTPException(409, "等待执行器就绪")
        manager.audio.add(root)
        joined = True
        async with (
            connect(
                service_url("recognizer"), open_timeout=5, close_timeout=2, proxy=None, compression=None
            ) as verifier,
            connect(
                service_url("voice"), open_timeout=5, close_timeout=2, max_size=1024**2, proxy=None
            ) as backend,
        ):
            asr = json.loads(await asyncio.wait_for(verifier.recv(), 5))
            if asr.get("type") != "asr.ready" or asr.get("sample_rate") != 16000:
                raise HTTPException(503, "中文整句转写未就绪")
            await backend.send(json.dumps(greeting(), ensure_ascii=False))
            ready = json.loads(await asyncio.wait_for(backend.recv(), 40))
            if (
                ready.get("type") != "session.ready"
                or ready.get("input_sample_rate") != 16000
                or (
                    ready.get("output_sample_rate") != 48000
                    or ready.get("frame_ms") != 80
                    or not ready.get("user_asr")
                    or not ready.get("result_speech")
                )
            ):
                raise HTTPException(503, "语音服务未就绪，或未开启流式转写")
            manager.check(root, identity)
            await ws.send_json(
                {
                    "type": "session.ready",
                    "input_sample_rate": 16000,
                    "output_sample_rate": 48000,
                    "voice": ready.get("voice"),
                    "model": ready.get("model"),
                    "review_model": asr.get("model"),
                }
            )
            await relay(ws, backend, verifier, manager, root, attempt, identity, authorize)
    except (
        OSError,
        TimeoutError,
        ConnectionClosed,
        InvalidHandshake,
        HTTPException,
        ValueError,
        TypeError,
        WebSocketDisconnect,
    ) as exc:
        try:
            await ws.send_json(
                dict(
                    type="error",
                    message=exc.detail
                    if isinstance(exc, HTTPException)
                    else "语音通道已断开，可继续使用文字",
                )
            )
        except (RuntimeError, OSError, WebSocketDisconnect):
            pass
    finally:
        if joined:
            manager.audio.discard(root)
        try:
            await ws.close()
        except (RuntimeError, OSError, WebSocketDisconnect):
            pass


async def relay(ws, backend, verifier, manager, root, attempt, identity, authorize):
    turns = Turns()
    echo = EchoFilter()
    speech = ConfirmedSpeech()
    total_in = total_out = suppressed = 0
    start = time.monotonic_ns()
    log_path = attempt / "audio-events.jsonl"
    state = load(attempt / "state.json")
    start_seq = state["seq"]
    await backend.send(json.dumps(digest(state), ensure_ascii=False))
    markers = {}
    send_lock = asyncio.Lock()
    speech_span = 0
    listening = False

    def record(kind, **payload):
        entry = dict(
            kind=kind,
            session=turns.session,
            wall_monotonic_ns=time.monotonic_ns(),
            wall_time_ms=time.time_ns() // 1_000_000,
            step_id=state.get("step_id"),
            sim_time_s=state.get("sim_time_s"),
            goal_version=state.get("goal_version"),
            payload=payload,
        )
        with log_path.open("a") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def allowed():
        return authorize() and manager.owned(root, identity)

    async def send(msg):
        nonlocal total_out
        async with send_lock:
            if isinstance(msg, bytes):
                total_out += len(msg) // 2
                echo.sent(msg)
                await asyncio.wait_for(ws.send_bytes(msg), 1.5)
            else:
                await asyncio.wait_for(ws.send_json(msg), 2)

    async def flush(reason):
        speech.interrupt()
        await send(dict(type="yield", reason=reason))

    async def microphone():
        nonlocal total_in
        while allowed():
            message = await asyncio.wait_for(ws.receive(), 12)
            if message["type"] == "websocket.disconnect":
                return
            if (payload := message.get("bytes")) is not None:
                total_in += 1
                if total_in > 32 + (time.monotonic_ns() - start) / 60_000_000:
                    raise ValueError("invalid microphone clock")
                pcm = echo.clean(payload)
                await asyncio.wait_for(asyncio.gather(backend.send(pcm), verifier.send(pcm)), 2)
            elif text := message.get("text"):
                if len(text) > 512:
                    raise ValueError("invalid playback update")
                event = json.loads(text)
                if not isinstance(event, dict):
                    raise ValueError("invalid playback update")
                kind = event.get("type")
                if kind == "playback.drained" and str(event.get("id")) in markers:
                    marker = str(event["id"])
                    item = markers.pop(marker)
                    await backend.send(json.dumps({"type": "playback.drained", "id": marker}))
                    heard = event.get("heard") is True
                    record(
                        kind,
                        id=marker,
                        heard=heard,
                        seq=item.sequence,
                        heard_text=item.text if heard else None,
                    )
                elif kind == "playback.flushed":
                    record(
                        kind,
                        dropped_ms=int(event.get("dropped_ms", 0)),
                        played_ms=int(event.get("played_ms", 0)),
                    )
                elif kind == "mic.stats":
                    record(kind, skipped=int(event.get("skipped", 0)))
                elif kind == "session.end":
                    return
        raise HTTPException(403, "控制权已失效")

    async def transcripts():
        nonlocal listening, speech_span
        async for raw in verifier:
            if not allowed():
                return
            event = json.loads(raw)
            kind = event["type"]
            span = event["span"]
            attributes = {k: v for k, v in event.items() if k != "type"}
            if kind == "speech.begin":
                speech_span = span
                listening = True
                record(kind, **attributes)
                # Barge-in revokes only playback, never motion.
                await flush("speech.begin")
                await send(dict(type="speech.begin", span=span))
            elif kind == "speech.end":
                record(kind, **attributes)
            elif kind == "speech.final":
                if span != speech_span or not listening:
                    record("speech.ignored", span=span, reason="newer_span")
                    continue
                listening = False
                reviewed = event["text"]
                final = dict(type="user.text", final=True, text=reviewed, delta="")
                cmd, action = turns.route(final)
                record("user.text", **attributes, decision=action)
                await send(final)
                if cmd:
                    tick = time.monotonic_ns()
                    queued = await manager.enqueue(
                        root, cmd, identity=identity, source="voice", received_ns=tick
                    )
                    record("voice.dispatched", event_id=cmd.event_id, via=action, span=span)
                    await send(queued)
                else:
                    await send(dict(type="speech.ignored", reason=action))
            elif kind == "speech.rejected":
                if span == speech_span:
                    listening = False
                record(kind, **attributes)
                await send(event)

    async def replies():
        nonlocal suppressed
        async for message in backend:
            if not allowed():
                return
            if isinstance(message, bytes):
                if speech.audio(message):
                    await send(message)
                continue
            event = json.loads(message)
            kind = event["type"]
            frame = event.get("frame")
            if kind == "error":
                raise HTTPException(503, "语音模型返回异常，请重新连接")
            if kind == "user.text":
                # Native captions are a latency aid. Only the bounded VAD span
                # reviewed by Qwen ASR can generate a final command.
                if listening and not event.get("final"):
                    await send(dict(type=kind, delta=event.get("delta", ""), final=False))
                continue
            if kind == "tool_call":
                _, decision = turns.route(event)
                record(kind, name=event.get("name"), decision=decision, frame=frame)
            elif kind == "yield":
                record(kind, frame=frame, source=event.get("source"))
                if speech.authorized:
                    await flush("model_yield")
                else:
                    speech.reset()
            elif kind == "reply.started":
                speech.reset()
                speech.started = True
            elif kind == "reply.text":
                authorized = speech.authorized
                approved = speech.append(event.get("delta", ""))
                if approved and not listening:
                    item, held = approved
                    record("reply.started", frame=frame, seq=item.sequence, text=item.text)
                    turns.route(dict(type="reply.started"))
                    turns.route(dict(type="reply.text", delta=item.text))
                    await send(dict(type="reply.started", frame=frame))
                    await send(dict(type="reply.text", delta=item.text))
                    for pcm in held:
                        if speech.authorized is not item:
                            break
                        await send(pcm)
                elif (authorized and not speech.authorized) or (approved and listening):
                    await flush("revoked")
            elif kind == "audio.end":
                marker = str(event["id"])
                item = speech.authorized
                if item and len(markers) < 32:
                    markers[marker] = item
                    record(kind, id=marker, samples=event.get("samples"), seq=item.sequence)
                    await send(dict(type=kind, id=marker))
                else:
                    # This audio was never queued in the browser.
                    await backend.send(json.dumps(dict(type="playback.drained", id=marker)))
            elif kind == "reply.done":
                if speech.authorized:
                    record(kind, frame=frame, reason=event.get("reason"), seq=speech.authorized.sequence)
                    await send(dict(type=kind, reason=event.get("reason")))
                else:
                    suppressed += 1
                    record("reply.suppressed", frame=frame, reason=event.get("reason"))
                speech.reset()
            elif kind in {"stats", "session.continued"}:
                values = {
                    k: event[k]
                    for k in ("frame", "input_lag_ms", "frame_ms_p50", "backlog_frames")
                    if k in event
                }
                record(kind, **values)
                await send(dict(type=kind, **values))

    async def notices():
        nonlocal state
        offset = 0
        seq = start_seq
        while allowed():
            offset_next, events = await asyncio.to_thread(read_since, attempt / "events.jsonl", offset, seq)
            previous = state
            state = load(attempt / "state.json")
            if state["goal_version"] != previous["goal_version"]:
                # A text edit or a stage transition can also invalidate audio.
                await flush("goal_changed")
            elif previous["state"] == "HOLD_PENDING" and state["state"] == "HELD":
                # The earlier request and the physical receipt share a version.
                # A queued "waiting" must not outlive the boundary.
                await flush("hold_reached")
            if events and (
                events[-1]["goal_version"] > state["goal_version"]
                or state["state"] == "HOLD_PENDING"
                and any(
                    e["kind"] == "motion.held" and e["goal_version"] == state["goal_version"]
                    for e in events
                )
            ):
                # The journal is appended before the atomic snapshot. Re-read
                # this batch once the corresponding state has been published.
                await asyncio.sleep(0.04)
                continue
            offset = offset_next
            for event in events:
                seq = event["seq"]
                if msg := receipt(event):
                    if event["goal_version"] != state["goal_version"] or (
                        event["payload"].get("state") == "HOLD_PENDING" and state["state"] == "HELD"
                    ):
                        record("reply.stale", seq=seq)
                        continue
                    if listening and msg.get("spoken"):
                        record("reply.deferred", seq=seq)
                        continue
                    speech.expect(msg, seq, state["goal_version"])
                    await backend.send(json.dumps(msg, ensure_ascii=False))
                    record("tool.notice", seq=seq, kind_sent=event["kind"])
            if state["state"] in {"ENDED", "FAILED"} or load(root / "status.json")["status"] != "running":
                return
            await asyncio.sleep(0.08)

    record("session.started")
    try:
        await together(microphone(), replies(), transcripts(), notices())
    finally:
        record(
            "session.ended",
            input_packets=total_in,
            output_samples=total_out,
            suppressed_echo=echo.suppressed,
            unverified_replies=suppressed,
        )
