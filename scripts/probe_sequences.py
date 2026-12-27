"""Continuous short-turn probe. Preserve VAD history between nearby requests."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import wave
from pathlib import Path

from websockets.asyncio.client import connect

from brain.intents import classify
from contracts.messages import Command
from memory.journal import load, save

ROOT = Path("artifacts/verification")
# Reproduce both historical pause/resume packet phases, then contrast a
# phonetically similar acknowledgement against motion commands.
TEST = [
    (38, "paired_pcm", "t288-hold"),
    (78, "paired_pcm", "t288-resume"),
    (135, "contrasts", "thanks"),
    (178, "contrasts", "not_pause"),
    (222, "contrasts", "no_motion"),
    (263, "contrasts", "positive"),
    (301, "paired_pcm", "t288-hold"),
    (341, "paired_pcm", "t288-resume"),
    (380, "contrasts", "pause_only"),
    (420, "contrasts", "not_go"),
    (472, "contrasts", "not_cancel"),
    (524, "contrasts", "thanks"),
]


async def run(args):
    items = []
    buffer = bytearray(585 * 2560)
    for start, folder, key in TEST:
        directory = ROOT / folder
        entry = load(directory / "index.json")["utterances"][key]
        with wave.open(str(directory / entry["filename"])) as clip:
            raw = clip.readframes(clip.getnframes())
        end = start * 2560 + len(raw)
        buffer[start * 2560 : end] = raw
        items.append(dict(key=key, expected=entry["intent"], start=start * 80, end=end // 32))
    records = []
    async with connect(args.url, proxy=None) as ws:
        assert json.loads(await ws.recv())["type"] == "asr.ready"
        start = time.monotonic()

        async def receive():
            async for wire in ws:
                event = json.loads(wire)
                if event["type"] in {"speech.final", "speech.rejected"}:
                    event["ms"] = round(1000 * (time.monotonic() - start))
                    event["intent"] = (
                        str(classify(Command(text=event["text"])).intent) if event.get("text") else None
                    )
                    records.append(event)
                    print(event.get("text"), event["intent"], flush=True)

        task = asyncio.create_task(receive())
        for i in range(585):
            await asyncio.sleep(max(0, start + i * 0.08 - time.monotonic()))
            await ws.send(bytes(buffer[i * 2560 : (i + 1) * 2560]))
        await ws.close()
        await task
    for item in items:
        observed = [r for r in records if item["start"] - 370 <= r.get("from_ms", -1000) < item["end"]]
        item["correct"] = [r["intent"] for r in observed] == [item["expected"]]
    result = dict(
        correct=sum(r["correct"] for r in items),
        total=len(items),
        packets=585,
        items=items,
        records=records,
    )
    save(args.out, result)
    print(result["correct"], "/", result["total"], "correct", len(records), "transcripts")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default=os.getenv("DUPLEX_RECOGNIZER_URL", "ws://127.0.0.1:8766"))
    p.add_argument("--out", default=ROOT / "conversation-offsets.json", type=Path)
    asyncio.run(run(p.parse_args()))
