"""Offline recognition sensitivity to packet alignment and room noise.

All candidate settings receive the same detected audio. The ASR model gets
neither a task identifier nor any clip-specific transcript or goal hint.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import os
import wave
from pathlib import Path

import numpy as np
import torch

from brain.intents import classify
from contracts.messages import Command
from memory.journal import load, save
from scripts.recognizer import PACKET, RATE, Recognizer, VoiceActivity

CONTEXT = "室内机器人导航，人和机器人正在对话。可能涉及暂停、继续、改道、恢复原任务、取消、观察、询问、肯定、否定和致谢。"
ROOT = Path("artifacts/verification")


def prepare(file, offset, room):
    with wave.open(str(file)) as w:
        assert (w.getframerate(), w.getsampwidth(), w.getnchannels()) == (16000, 2, 1)
        data = w.readframes(w.getnframes())
    data = np.frombuffer(data, "<i2").astype(float)
    pad = (offset + 480) * 16
    audio = np.pad(data, (pad, 2 * RATE))
    if room:
        y = audio * 0.25
        for shift, gain in [(260, 0.085), (731, 0.039), (1810, 0.018)]:
            y[shift:] += gain * audio[:-shift]
        audio = y + np.random.default_rng(42).normal(0, 165, len(y))
    return audio.clip(-32768, 32767).astype("<i2")


def segment(model, file, offset, room, adaptive=True):
    model.reset_states()
    detector = VoiceActivity(model, 960, adaptive=adaptive)
    x = prepare(file, offset, room)
    for i in range(0, len(x) - PACKET, PACKET):
        for event, y in detector.feed(x[i : i + PACKET].tobytes()):
            if event["type"] in ("speech.end", "speech.rejected"):
                yield y


def canonical(x):
    """Anchor short requests to speech energy rather than chunk phase."""
    width = 160
    samples = x[: len(x) // width * width].reshape(-1, width)
    rms = np.sqrt(np.mean(samples**2, axis=1))
    active = np.flatnonzero(rms > max(0.004, np.max(rms) * 0.065))
    if not len(active):
        return x
    start = max(0, active[0] * width - 480)
    end = min(len(x), active[-1] * width + 800)
    # Keep enough padding for leading consonants and the encoder's context.
    data = x[start:end]
    return np.pad(data, (1600, 2400))


def recognize(engine, x, mode):
    if x is None:
        return None
    if mode == "consensus":
        return engine.transcribe(x)
    context = CONTEXT if "hint" in mode else ""
    if "trim" in mode:
        x = canonical(x)
    return engine.asr.transcribe(audio=(x, RATE), language="Chinese", context=context)[0].text.strip()


def assess(rows):
    for key in list(rows[0]["trials"]):
        cases = [(r, r["trials"][key]) for r in rows]
        errors = [
            f"{r['name']}@{r['offset']}:{','.join(t['texts'])}"
            for r, t in cases
            if t["intents"] != [r["expected"]]
        ]
        print(key, len(cases) - len(errors), "/", len(cases), errors[:12], flush=True)


@torch.inference_mode()
def main(args):
    torch.set_num_threads(2)
    source = Path(inspect.getfile(classify))
    signature = hashlib.sha256(source.read_bytes()).hexdigest()
    engine = Recognizer(os.environ["DUPLEX_LOCAL"] + "/models/Qwen3-ASR-1.7B")
    rows = []
    for dataset in args.data:
        directory = ROOT / dataset
        table = load(directory / "index.json")["utterances"]
        for name, val in table.items():
            file = directory / val["filename"]
            if hashlib.sha256(file.read_bytes()).hexdigest() != val["sha256"]:
                raise ValueError(f"audio differs from the index for {name}")
            for offset in args.phase:
                xs = list(segment(engine.vad, file, offset, args.noise, not args.fixed))
                row = dict(
                    dataset=dataset,
                    name=name,
                    text=val["text"],
                    expected=val["intent"],
                    offset=offset,
                    room=args.noise,
                    sha256=val["sha256"],
                    trials={},
                )
                for mode in args.methods:
                    texts = [recognize(engine, x, mode) or "" for x in xs]
                    row["trials"][mode] = dict(
                        texts=texts,
                        intents=[str(classify(Command(text=s)).intent) if s else "rejected" for s in texts],
                    )
                rows.append(row)
            print(
                dataset,
                name,
                [r["trials"][args.methods[0]]["texts"] for r in rows[-len(args.phase) :]],
                flush=True,
            )
            save(args.out, dict(context=CONTEXT, adaptive=not args.fixed, classifier=signature, rows=rows))
        assess(rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", nargs="+", default=["paired_pcm", "paired_live_pcm", "speech", "contrasts"])
    p.add_argument(
        "--methods",
        nargs="+",
        default=["raw", "hint", "trim", "trim_hint"],
        choices=["raw", "hint", "trim", "trim_hint", "consensus"],
    )
    p.add_argument("--phase", nargs="+", type=int, default=[0, 16, 8, 24])
    p.add_argument("--noise", action="store_true")
    p.add_argument(
        "--fixed", action="store_true", help="Disable adaptive room and short-turn VAD settings."
    )
    p.add_argument("--out", type=Path, default=ROOT / "asr-alignment.json")
    a = p.parse_args()
    main(a)
