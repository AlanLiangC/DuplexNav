"""Measure utterance segmentation and intent on clean and simulated far-field speech."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time

import numpy as np
from websockets.asyncio.client import connect

from brain.amphion import MIC_BYTES
from brain.intents import classify
from contracts.messages import Command
from memory.journal import save
from scripts.probe_voice import DIRECTORY, packets


def stream(names, gap, noise=False):
    table = json.loads((DIRECTORY / "index.json").read_text())["utterances"]
    silence = bytes(MIC_BYTES)
    data = [silence] * 12
    schedule = []
    for name in names.split(",") if names else table:
        audio = list(packets(name))
        schedule.append(
            dict(
                name=name,
                start_ms=len(data) * 80,
                end_ms=(len(data) + len(audio)) * 80,
                expected=table[name]["intent"],
                text=table[name]["text"],
            )
        )
        data += audio + [silence] * round(gap / 0.08)
    data += [silence] * 12
    if noise:
        x = np.frombuffer(b"".join(data), dtype="<i2").astype(float)
        r = np.random.default_rng(42)
        y = x * 0.25
        for shift, gain in [(260, 0.085), (731, 0.039), (1810, 0.018)]:
            y[shift:] += gain * x[:-shift]
        y += r.normal(0, 165, len(x))
        data = [v.tobytes() for v in y.clip(-32768, 32767).astype("<i2").reshape(-1, MIC_BYTES // 2)]
    return schedule, data


async def probe(args):
    schedule, data = stream(args.names, args.gap, args.noise)
    start_at = time.monotonic()
    results = []
    url = os.getenv("DUPLEX_RECOGNIZER_URL", "ws://127.0.0.1:8766")
    async with connect(url, proxy=None, open_timeout=5, close_timeout=2) as ws:
        hello = json.loads(await asyncio.wait_for(ws.recv(), 12))
        assert hello["type"] == "asr.ready"
        start = time.monotonic()

        async def read():
            async for raw in ws:
                e = json.loads(raw)
                e["at_ms"] = int((time.monotonic() - start) * 1000)
                if e["type"] == "speech.final" and e["text"]:
                    e["intent"] = classify(Command(text=e["text"])).intent
                    print(e, flush=True)
                results.append(e)

        task = asyncio.create_task(read())
        for i, b in enumerate(data):
            await asyncio.sleep(max(0, start + i * 0.08 - time.monotonic()))
            await ws.send(b)
        await ws.close()
        await task

    def align(row):
        items = [
            e for e in results if e.get("intent") and row["start_ms"] - 350 <= e["from_ms"] < row["end_ms"]
        ]
        return dict(
            **row,
            heard=[e["text"] for e in items],
            intents=[e["intent"] for e in items],
            correct=len(items) == 1 and items[0]["intent"] == row["expected"],
            end_to_final_ms=(items[-1]["at_ms"] - row["end_ms"]) if items else None,
        )

    rows = [align(row) for row in schedule]
    summary = dict(
        test="simulated_far_field" if args.noise else "clean",
        model=hello["model"],
        wall_s=round(time.monotonic() - start_at, 2),
        total=len(rows),
        packets=len(data),
        single_correct=sum(r["correct"] for r in rows),
        extra_or_missed=[r["name"] for r in rows if len(r["heard"]) != 1],
        unassigned=sum(bool(e.get("intent")) for e in results) - sum(len(r["heard"]) for r in rows),
    )
    print(summary)
    save(DIRECTORY / (args.out + ".json"), dict(summary=summary, turns=rows, events=results))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--names")
    p.add_argument("--gap", type=float, default=1.6)
    p.add_argument("--noise", action="store_true")
    p.add_argument("--out", default="stream")
    asyncio.run(probe(p.parse_args()))
