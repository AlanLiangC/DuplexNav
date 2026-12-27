"""Measure intent routing on the very same offline ASR transcripts.

A trial counts only if exactly one decision is made with the reference intent.
A rejected transcript or split command stays in the denominator.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
from collections import Counter
from pathlib import Path

from brain.intents import classify
from contracts.messages import Command
from evaluation.reports import csv_file
from memory.journal import load, save


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def classify_text(text):
    return str(classify(Command(text=text)).intent) if text.strip() else "rejected"


def check_rows(source, speaker, noise, cfg):
    """Require exactly the planned cases and packet offsets, in any order."""
    expected = {(name, ms) for name in cfg["utterances"] for ms in cfg["offset_ms"]}
    rows = source["rows"]
    if not source.get("adaptive") or len(rows) != len(expected):
        raise ValueError("incomplete panel or VAD setting mismatch")
    output = []
    for item in rows:
        identity = item["name"], item["offset"]
        if identity not in expected:
            raise ValueError("duplicate or unknown trial")
        expected.remove(identity)
        if (
            item["dataset"] != "challenge-" + speaker
            or item["room"] != noise
            or [item["text"], item["expected"]] != cfg["utterances"][item["name"]]
        ):
            raise ValueError("condition mismatch")
        trial = item["trials"]["consensus"]
        if len(trial["texts"]) != len(trial["intents"]):
            raise ValueError("unaligned transcript and decision records")
        after = [classify_text(text) for text in trial["texts"]]
        output.append(
            dict(
                speaker=speaker,
                noise=noise,
                name=item["name"],
                offset_ms=item["offset"],
                sha256=item["sha256"],
                expected=item["expected"],
                text=item["text"],
                transcript=" / ".join(trial["texts"]),
                original=" / ".join(trial["intents"]),
                updated=" / ".join(after),
                original_ok=trial["intents"] == [item["expected"]],
                updated_ok=after == [item["expected"]],
                rejected=not after or "rejected" in after,
                split=len(after) > 1,
                false_hold="hold" in after and item["expected"] != "hold",
                missed_hold=after != ["hold"] and item["expected"] == "hold",
            )
        )
    return output


def aggregate(rows):
    return dict(
        trials=len(rows),
        clips=len({r["sha256"] for r in rows}),
        expected_holds=sum(x["expected"] == "hold" for x in rows),
        counts=Counter(row["expected"] for row in rows),
        **{
            k: sum(bool(r[k]) for r in rows)
            for k in ("original_ok", "updated_ok", "rejected", "split", "false_hold", "missed_hold")
        },
    )


def regression(folder):
    """Score the earlier tuning corpus as recorded, with no new audio or ASR."""
    counts = {"speech": 12, "contrasts": 20, "paired_pcm": 12, "paired_live_pcm": 12}
    offsets = (0, 8, 16, 24)
    baseline, results = {}, {}
    for label, noise in (("clean", False), ("noise", True)):
        path = folder / ("asr-adaptive-noise.json" if noise else "asr-adaptive.json")
        seen, outcomes = set(), []
        for row in load(path)["rows"]:
            ds, key = row["dataset"], row["name"]
            identity = ds, key, row["offset"]
            if (
                ds not in counts
                or row["offset"] not in offsets
                or row["room"] is not noise
                or identity in seen
            ):
                raise ValueError("duplicate or wrong regression condition")
            seen.add(identity)
            ref = row["text"], row["expected"]
            if baseline.setdefault((ds, key), ref) != ref:
                raise ValueError("regression reference changed")
            texts = row["trials"]["consensus"]["texts"]
            outcomes.append([classify_text(s) for s in texts] == [row["expected"]])
        expected = {(ds, key, ms) for ds, key in baseline for ms in offsets}
        if Counter(ds for ds, _ in baseline) != counts or seen != expected:
            raise ValueError("incomplete regression corpus")
        results[label] = dict(trials=len(outcomes), correct=sum(outcomes), input_sha256=digest(path))
    return results


def audit(folder, config, *, development=False, out=None, regression_dir=None):
    cfg = load(config)
    voices = list(cfg["development_voices"])
    if not development:
        voices.append(cfg["validation_voice"])
    results, signatures, hashes = {}, set(), {}
    full = []
    for speaker in voices:
        for condition in ("clean", "noise"):
            key = f"{speaker}-{condition}"
            source = load(folder / f"{key}.json")
            signatures.add(source["classifier"])
            rows = check_rows(source, speaker, condition == "noise", cfg)
            for row in rows:
                identity = speaker, row["name"]
                if hashes.setdefault(identity, row["sha256"]) != row["sha256"]:
                    raise ValueError("condition uses a different clip")
            full.extend(rows)
            results[key] = aggregate(rows)
    if len(signatures) != 1 or len(set(hashes.values())) != len(hashes):
        raise ValueError("expected the same original classifier and unique audio for every prompt")
    totals = dict(
        plan=digest(config),
        original_classifier=signatures.pop(),
        updated_classifier=digest(Path(inspect.getfile(classify))),
        supplied_text=dict(
            n=len(cfg["utterances"]),
            correct=sum(classify_text(x) == y for x, y in cfg["utterances"].values()),
        ),
        conditions=results,
        development=aggregate([r for r in full if r["speaker"] in cfg["development_voices"]]),
        validation=None
        if development
        else aggregate([r for r in full if r["speaker"] == cfg["validation_voice"]]),
        total=aggregate(full),
    )
    if regression_dir:
        totals["regression"] = regression(regression_dir)
    suffix = "-development" if development else ""
    out = out or folder
    out.mkdir(parents=True, exist_ok=True)
    dst = out / f"results{suffix}.json"
    if dst.exists() and load(dst)["updated_classifier"] != totals["updated_classifier"]:
        raise ValueError("Use --out to keep the previous classifier result intact")
    save(dst, totals)
    csv_file(out / f"trials{suffix}.csv", full, list(full[0]))
    for name, item in results.items():
        print(
            name,
            item["original_ok"],
            "->",
            item["updated_ok"],
            "/",
            item["trials"],
            "rejected",
            item["rejected"],
            "split",
            item["split"],
        )
    return totals


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", nargs="?", type=Path, default=Path("artifacts/verification/mandarin-s42"))
    p.add_argument("--config", type=Path, default=Path("configs/voice-challenge.json"))
    p.add_argument("--development", action="store_true")
    p.add_argument("--out", type=Path, help="Keep a separate result for a new classifier version")
    p.add_argument("--regression-dir", type=Path, help="Path to the two earlier asr-adaptive*.json files")
    args = p.parse_args()
    audit(
        args.folder,
        args.config,
        development=args.development,
        out=args.out,
        regression_dir=args.regression_dir,
    )
