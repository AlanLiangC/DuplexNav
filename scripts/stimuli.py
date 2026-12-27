"""Synthesize a fixed Mandarin command set for reproducible microphone tests.

This process is only used to generate test inputs. It does not speak for the
robot or substitute for the online microphone.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel
from scipy.signal import resample_poly

TEXTS = {
    "nostop": ("先别停。", "ack"),
    "pause": ("停一下。", "hold"),
    "resume": ("嗯，继续。", "resume"),
    "change": ("不是，回去。", "hold"),
    "correction": ("我本来想去客厅，算了，还是改去厨房吧。", "replace"),
    "where": ("现在要去哪儿？", "query"),
    "append": ("完成后回到起点。", "append"),
    "origin": ("你还记得我们从哪儿出发吗？", "query"),
    "monitor": ("顺便留意一下门边的开关。", "monitor"),
    "interrupt": ("等一下，先回门口。", "interrupt"),
    "continue": ("继续刚才的任务。", "resume"),
    "query": ("你看到了什么？", "query"),
}

CONTRASTS = {
    "thanks": ("嗯，谢谢。", "ack"),
    "no_thanks": ("不用了，谢谢。", "ack"),
    "positive": ("嗯，继续。", "resume"),
    "pause_only": ("停。", "hold"),
    "pause_firm": ("停，停下。", "hold"),
    "not_pause": ("不要停下来。", "ack"),
    "not_go": ("不要继续走了。", "hold"),
    "not_cancel": ("先不要取消任务。", "ack"),
    "why": ("你为什么停下来了？", "query"),
    "correction_pause": ("继续走，不对，先停一下。", "hold"),
    "no_motion": ("先别动。", "hold"),
    "agree": ("嗯。", "ack"),
    "acknowledge": ("好的，我知道了。", "ack"),
    "resume_task": ("请你继续导航。", "resume"),
    "location": ("能告诉我现在在哪吗？", "query"),
    "change_goal": ("请改去窗户旁边。", "replace"),
    "add": ("完成这个任务后去卧室。", "append"),
    "repeat": ("碰到门的时候请告诉我。", "monitor"),
    "return": ("不是，我是想让你回到起点。", "replace"),
    "temporary": ("临时去一下厨房，然后回来。", "interrupt"),
}


def paired_texts():
    """Read the predeclared keyboard transcript, including repeated conditions."""
    rows = {}
    for file in sorted(Path("configs/interventions").glob("*.json")):
        for row in json.loads(file.read_text()):
            cmd = row["command"]
            rows[cmd["event_id"]] = cmd["text"], row["expect"]
    return rows


def generate(out, model, speaker, texts):
    torch.manual_seed(42)
    out.mkdir(exist_ok=True, parents=True)
    tts = Qwen3TTSModel.from_pretrained(
        model, device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa"
    )
    rows = {}
    for name, (text, intent) in texts.items():
        audio, rate = tts.generate_custom_voice(
            text=text, language="Chinese", speaker=speaker, max_new_tokens=180
        )
        y = resample_poly(audio[0], 16000, rate)
        y = y * (0.75 / max(0.01, np.max(np.abs(y))))
        path = out / (name + ".wav")
        sf.write(path, y, 16000, subtype="PCM_16")
        rows[name] = dict(
            text=text,
            intent=intent,
            sample_rate=16000,
            samples=len(y),
            filename=path.name,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        print(name, round(len(y) / 16000, 2), flush=True)
    (out / "index.json").write_text(
        json.dumps(
            dict(model=Path(model).name, speaker=speaker, utterances=rows), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--interventions", action="store_true", help="Use the five paired protocols.")
    group.add_argument("--contrasts", action="store_true", help="Additional Mandarin minimal pairs.")
    group.add_argument("--challenge", action="store_true", help="Negation and paraphrase panel.")
    p.add_argument(
        "--model",
        default=os.getenv(
            "TTS_WEIGHTS", "/inspire/hdd/global_public/public_models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
        ),
    )
    p.add_argument("--speaker", default="Ryan")
    args = p.parse_args()
    tag = "contrasts" if args.contrasts else "paired_pcm" if args.interventions else "speech"
    output = args.out or Path("artifacts/verification") / tag
    texts = CONTRASTS if args.contrasts else paired_texts() if args.interventions else TEXTS
    if args.challenge:
        plan = json.loads(Path("configs/voice-challenge.json").read_text())
        if args.speaker not in [*plan["development_voices"], plan["validation_voice"]]:
            p.error("select a challenge speaker from configs/voice-challenge.json")
        texts = plan["utterances"]
        output = args.out or Path("artifacts/verification") / ("challenge-" + args.speaker)
        if (output / "index.json").exists():
            p.error("existing challenge data, use --out with a new directory")
    generate(output, args.model, args.speaker, texts)
