"""Replay synthetic test utterances at the native 80 ms microphone cadence."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import wave
from pathlib import Path

from websockets.asyncio.client import connect

from brain.amphion import MIC_BYTES, Turns, greeting, tool_notice
from brain.intents import classify
from gateway.services import service_url
from memory.journal import save

DIRECTORY = Path("artifacts/verification/speech")


def packets(name):
    with wave.open(str(DIRECTORY / (name + ".wav"))) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise ValueError("expected mono 16k PCM")
        while data := w.readframes(MIC_BYTES // 2):
            yield data.ljust(MIC_BYTES, b"\0")


async def probe(args):
    entry = json.loads((DIRECTORY / "index.json").read_text())
    table = entry["utterances"]
    names = args.names.split(",") if args.names else list(table)
    timeline = []
    schedule = []
    silence = bytes(MIC_BYTES)
    data = [silence] * 10
    for name in names:
        clips = list(packets(name))
        schedule.append(
            dict(
                name=name,
                start_ms=len(data) * 80,
                end_ms=(len(data) + len(clips)) * 80,
                expected=table[name]["intent"],
                text=table[name]["text"],
            )
        )
        data += clips + [silence] * int(args.gap / 0.08)
    data += [silence] * 60
    total_samples = 0
    async with connect(service_url("voice"), proxy=None, open_timeout=8, close_timeout=2) as ws:
        t = time.monotonic()
        await ws.send(json.dumps(greeting(), ensure_ascii=False))
        ready = json.loads(await asyncio.wait_for(ws.recv(), 60))
        if ready["type"] != "session.ready":
            raise RuntimeError(ready)
        print("ready", ready.get("model"), ready.get("user_asr"), flush=True)
        start = time.monotonic()
        report = dict(
            test="synthetic_pcm_input",
            ready_ms=(start - t) * 1000,
            expected_turns=schedule,
            total_packets=len(data),
            sample_rate=16000,
            events=timeline,
        )
        turns = Turns()

        async def read():
            nonlocal total_samples
            async for msg in ws:
                ms = round((time.monotonic() - start) * 1000)
                if isinstance(msg, bytes):
                    total_samples += len(msg) // 2
                    timeline.append(dict(type="pcm", at_ms=ms, samples=len(msg) // 2))
                    continue
                event = json.loads(msg)
                if event["type"] == "audio.end":
                    await ws.send(json.dumps({"type": "playback.drained", "id": event["id"]}))
                cmd, source = turns.route(event)
                if cmd is not None:
                    intent = classify(cmd).intent
                    timeline.append(
                        dict(type="intent", at_ms=ms, source=source, text=cmd.text, intent=intent)
                    )
                    print("ASR", ms, cmd.text, intent, flush=True)
                    await ws.send(
                        json.dumps(
                            tool_notice(
                                "语音输入测试中，已识别意图 "
                                + intent
                                + "。当前没有连接执行器，请只复述用户请求。",
                                done=True,
                            ),
                            ensure_ascii=False,
                        )
                    )
                elif event["type"] in {"reply.done", "yield", "error", "tool_call"}:
                    print(str(event)[:270], flush=True)
                timeline.append(dict(event, at_ms=ms))

        task = asyncio.create_task(read())
        for i, packet in enumerate(data):
            await asyncio.sleep(max(0, start + i * 0.08 - time.monotonic()))
            await ws.send(packet)
            if i % 125 == 0:
                save(DIRECTORY / (args.out + ".json"), report)
        await ws.send(json.dumps({"type": "session.end"}))
        await asyncio.wait_for(task, 20)
        report["audio_output_samples"] = total_samples
        report["observed_turns"] = [x for x in timeline if x["type"] == "intent"]
        report["yield_events"] = sum(x["type"] == "yield" for x in timeline)
        save(DIRECTORY / (args.out + ".json"), report)
        print("received", total_samples / 48000, "s", len(report["observed_turns"]), "turns")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--names")
    p.add_argument("--gap", type=float, default=2.8)
    p.add_argument("--out", default="probe")
    asyncio.run(probe(p.parse_args()))
