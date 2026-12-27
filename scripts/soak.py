"""Real-time service load test with synthetic PCM and unscored preview RGB.

No motion process is attached. Measures the speech channel alongside LightNav and
visual requests, keeping inference latency separate from executor response time.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
from websockets.asyncio.client import connect

from brain.amphion import DECODE, MIC_BYTES, Turns, greeting, spoken_notice
from brain.intents import classify
from brain.vision import Vision
from evaluation.catalog import episode, preview
from gateway.services import probe_gpu, service_url
from memory.journal import save
from nav.lightnav import Frame, Navigator
from scripts.probe_voice import DIRECTORY, packets

PANEL = [1, 235, 288, 341, 365, 370]


def percentile(numbers):
    numbers = [v for v in numbers if v is not None]
    if not numbers:
        return dict(n=0)
    return dict(
        n=len(numbers),
        p50=round(float(np.median(numbers)), 2),
        p95=round(float(np.quantile(numbers, 0.95)), 2),
        p99=round(float(np.quantile(numbers, 0.99)), 2),
        maximum=round(float(max(numbers)), 2),
    )


def schedule(seconds):
    table = json.loads((DIRECTORY / "index.json").read_text())["utterances"]
    # Both an ordinary exchange and an interruption every 30 seconds.
    names = list(table)
    data = [bytes(MIC_BYTES)] * int(seconds / 0.08)
    planned = []
    for k, start in enumerate(range(15, len(data), 375)):
        for j in range(2):
            name = names[(2 * k + j) % len(names)]
            msg = list(packets(name))
            end = start + len(msg)
            if end + 95 > len(data):
                break
            data[start:end] = msg
            planned.append(
                dict(name=name, intent=table[name]["intent"], start_ms=start * 80, end_ms=end * 80)
            )
            start = end + 36
    return planned, data


def summarize(path):
    events = [json.loads(v) for v in (path / "events.jsonl").read_text().splitlines() if v]
    meta = json.loads((path / "test.json").read_text())
    counts = Counter(e["kind"] for e in events)

    def values(name, key):
        return [e.get(key) for e in events if e["kind"] == name]

    latencies = []
    first_voice = []
    correct = 0
    turns = [e for e in events if e["kind"] == "turn"]
    for row in meta["planned"]:
        observed = [e for e in turns if row["start_ms"] - 350 <= e["from_ms"] < row["end_ms"]]
        if len(observed) == 1:
            result = observed[0]
            correct += int(result["intent"] == row["intent"])
            latencies.append(result["ms"] - row["end_ms"])
            spoken = next(
                (e for e in events if e["kind"] == "audio.first" and e.get("span") == result["span"]), None
            )
            if spoken:
                first_voice.append(spoken["ms"] - row["end_ms"])
    samples = values("gpu", "gpus")
    gpu = {}
    for row in samples:
        for g in row:
            gpu.setdefault(g["index"], []).append(g)
    last = next((e for e in reversed(events) if e["kind"] == "sent"), {})
    result = dict(
        elapsed_s=round(last.get("ms", 0) / 1000, 3),
        intended_seconds=meta["seconds"],
        planned_packets=meta["packets"],
        sent_packets=last.get("packets"),
        send_clock_lateness_ms=percentile(values("clock", "late_ms")),
        expected_turns=len(meta["planned"]),
        recognized=counts["turn"],
        single_correct=correct,
        turn_end_to_dispatch_ms=percentile(latencies),
        turn_end_to_first_verified_audio_ms=percentile(first_voice),
        recognition_compute_ms=percentile(values("turn", "latency_ms")),
        nav_round_trip_ms=percentile(values("nav", "elapsed_ms")),
        vision_round_trip_ms=percentile(values("vision", "elapsed_ms")),
        audio_input_lag_ms=percentile(values("stats", "input_lag_ms")),
        audio_backlog_frames=percentile(values("stats", "backlog_frames")),
        server_tick_ms=percentile(values("stats", "frame_ms_p50")),
        gpu={
            idx: dict(
                peak_mb=max(g["used_mb"] for g in logs),
                memory_mb=percentile([g["used_mb"] for g in logs]),
                utilization=percentile([g["percent"] for g in logs]),
            )
            for idx, logs in gpu.items()
        },
        readings=len(samples),
        events=counts,
        server_drop_observations=[
            e
            for e in events
            if e["kind"]
            in {"error", "speech.rejected", "input.dropped", "overload", "audio.drop", "dropped"}
        ][:20],
        packets_accounted=last.get("packets") == meta["packets"],
        final_server=next((e for e in reversed(events) if e["kind"] == "service"), None),
    )
    save(path / "summary.json", result)
    return result


async def soak(path, seconds, *, decode=None):
    path.mkdir(parents=True, exist_ok=False)
    planned, data = schedule(seconds)
    save(
        path / "test.json",
        dict(
            started_utc=datetime.now(UTC).isoformat(),
            seconds=seconds,
            title="Concurrent native inference · synthetic speech · preview RGB · no execution",
            planned=planned,
            decode=decode if decode is not None else DECODE,
            packets=len(data),
            pcm_hz=16000,
            frame_ms=80,
            panel=PANEL,
        ),
    )
    running = asyncio.Event()
    running.set()
    nav = Navigator(timeout=35)
    vision = Vision(timeout=32)
    spans = Turns()
    pending = []
    first = False
    current = None
    reply = ""
    t0 = time.monotonic()
    log = (path / "events.jsonl").open("w", buffering=1)

    def emit(kind, **details):
        line = dict(kind=kind, ms=round((time.monotonic() - t0) * 1000), **details)
        log.write(json.dumps(line, ensure_ascii=False) + "\n")
        if kind in {"error", "sent", "turn", "session.continued", "audio.first", "yield"}:
            print(line, flush=True)

    def probe(k, kind):
        n = PANEL[k % len(PANEL)]
        f = Frame(f"soak-{k}-{n}", 0, 0, preview(n))
        start = time.monotonic()
        if kind == "nav":
            try:
                nav.reset(f"load-test-{k}", episode(n)["instruction"])
                nav.predict(f)
            finally:
                nav.close()
        else:
            result = vision.inspect("根据这张图描述两件靠近墙壁的物品及其相对位置。只依据画面。", [f])
            if result.error:
                raise RuntimeError(result.error)
        return dict(number=n, elapsed_ms=round((time.monotonic() - start) * 1000, 2))

    async def images(kind, period):
        count = 0
        while running.is_set():
            try:
                info = await asyncio.to_thread(probe, count, kind)
                emit(kind, **info)
            except Exception as exc:
                emit("error", component=kind, error=str(exc)[:140])
            count += 1
            await asyncio.sleep(max(0.08, t0 + period * count - time.monotonic()))

    async def sample():
        async with httpx.AsyncClient(trust_env=False, timeout=3) as http:
            while running.is_set():
                try:
                    gpus = await asyncio.wait_for(probe_gpu(), 3)
                    emit("gpu", gpus=gpus)
                    res = await http.get(service_url("voice").replace("ws", "http", 1) + "/status")
                    res.raise_for_status()
                    service = res.json()
                    emit(
                        "service",
                        **{
                            k: service.get(k)
                            for k in (
                                "active_sessions",
                                "capacity",
                                "closed_with_error",
                                "shed_overloaded",
                                "long",
                                "refused",
                                "input_lag_ms_p99",
                                "tick_late_ms_p99",
                                "talker",
                            )
                        },
                    )
                except Exception as exc:
                    emit("error", component="probe", error=str(exc)[:140])
                await asyncio.sleep(8)

    async def listen_asr(ws, voice):
        async for raw in ws:
            item = json.loads(raw)
            kind = item.pop("type")
            if kind != "speech.final":
                emit(kind, **item)
                continue
            cmd, source = spans.route(dict(type="user.text", text=item["text"], final=True))
            if cmd is None:
                emit("ignored", decision=source, **item)
                continue
            intent = classify(cmd).intent
            emit("turn", intent=intent, via=source, **item)
            spoken = "测试语音已收到，正在检查响应和运行状态。"
            pending.append((item["span"], spoken))
            await voice.send(json.dumps(spoken_notice(spoken), ensure_ascii=False))

    async def listen_native(voice):
        nonlocal current, first, reply
        samples = 0
        async for raw in voice:
            if isinstance(raw, bytes):
                samples += len(raw) // 2
                if current and not first:
                    emit("audio.first", span=current)
                    first = True
                continue
            e = json.loads(raw)
            kind = e["type"]
            if kind == "user.text":
                if e.get("final"):
                    emit("caption", text=e.get("text"))
                continue
            if kind == "reply.started":
                reply = ""
                current = None
                first = False
            if kind == "reply.text":
                reply += e.get("delta", "")
                if pending and reply == pending[-1][1]:
                    current = pending[-1][0]
                    pending.clear()
                continue
            if kind == "audio.end":
                await voice.send(json.dumps({"type": "playback.drained", "id": e["id"]}))
            emit(
                kind,
                **{
                    key: v
                    for key, v in e.items()
                    if key not in ("type", "kind", "text", "tool_calls", "arguments", "memories")
                },
            )
        emit("audio.closed", samples=samples)

    try:
        async with (
            connect(service_url("voice"), proxy=None, close_timeout=3, open_timeout=6) as voice,
            connect(service_url("recognizer"), proxy=None, close_timeout=3, open_timeout=6) as verifier,
        ):
            hello = greeting()
            if decode is not None:
                hello["decode"] = decode
            await voice.send(json.dumps(hello, ensure_ascii=False))
            assert json.loads(await asyncio.wait_for(voice.recv(), 40))["type"] == "session.ready"
            assert json.loads(await asyncio.wait_for(verifier.recv(), 10))["type"] == "asr.ready"
            t0 = time.monotonic()
            tasks = [
                asyncio.create_task(fn)
                for fn in (
                    listen_native(voice),
                    listen_asr(verifier, voice),
                    sample(),
                    images("nav", 10),
                    images("vision", 25),
                )
            ]
            try:
                for i, packet in enumerate(data):
                    goal = t0 + i * 0.08
                    await asyncio.sleep(max(0, goal - time.monotonic()))
                    late = round((time.monotonic() - goal) * 1000, 2)
                    if i % 10 == 0 or late > 20:
                        emit("clock", i=i, late_ms=late)
                    if any(t.done() for t in tasks):
                        for t in tasks:
                            if t.done():
                                t.result()
                        raise RuntimeError(f"unexpected close at packet {i}")
                    await asyncio.gather(voice.send(packet), verifier.send(packet))
                await asyncio.sleep(max(0, t0 + seconds - time.monotonic()))
                emit("sent", packets=len(data))
                running.clear()
                await voice.send(json.dumps({"type": "session.end"}))
                await verifier.close()
                await asyncio.wait_for(asyncio.gather(*tasks), 60)
            finally:
                for job in tasks:
                    job.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as exc:
        emit("error", component="soak", error=str(exc)[:180])
        raise
    finally:
        log.close()
        vision.close()
        nav.close()
        print(json.dumps(summarize(path), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--path", type=Path, default=Path("artifacts/verification/soak"))
    parser.add_argument("--report", action="store_true")
    parser.add_argument(
        "--decode", type=json.loads, help="Native decode parameters. Use '{}' for the upstream defaults."
    )
    args = parser.parse_args()
    if args.report:
        print(json.dumps(summarize(args.path), ensure_ascii=False))
    else:
        asyncio.run(soak(args.path, args.seconds, decode=args.decode))
