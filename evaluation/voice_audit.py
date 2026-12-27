"""Compare turn delivery in native speech service load tests.

The fixed utterance in the service probe is identical on every turn. Only a
decoded, matching text followed by PCM receives an audio.first event. A later
arrival can be ambiguous when speech overlaps, so we count matches before the
next user turn separately. No playback or human listening is inferred.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from evaluation.compare import distribution
from evaluation.reports import csv_file
from memory.journal import load, save


def audit(path):
    metadata = load(path / "test.json")
    log = [json.loads(v) for v in (path / "events.jsonl").read_text().splitlines() if v]
    schedule = metadata["planned"]
    turns = [e for e in log if e["kind"] == "turn"]
    if len({t["span"] for t in turns}) != len(turns):
        raise ValueError(f"{path.name}: duplicate dispatch for one span")
    rows = []
    expected = Counter()
    used = set()
    end = 1000 * metadata["seconds"]
    for i, planned in enumerate(schedule):
        matches = [t for t in turns if planned["start_ms"] - 350 <= t["from_ms"] < planned["end_ms"]]
        next_start = schedule[i + 1]["start_ms"] if i + 1 < len(schedule) else end
        row = dict(
            run=path.name,
            turn=i + 1,
            stimulus=planned["name"],
            intent=planned["intent"],
            start_ms=planned["start_ms"],
            end_ms=planned["end_ms"],
            available_ms=next_start - planned["end_ms"],
            n_dispatch=len(matches),
            correct=len(matches) == 1 and matches[0]["intent"] == planned["intent"],
            span=None,
            dispatch_ms=None,
            native_read_ms=None,
            audio_ms=None,
            before_next=False,
            held=False,
            held_ms=None,
            yields=0,
            previous_continuations=0,
        )
        rows.append(row)
        if len(matches) != 1:
            continue
        t = matches[0]
        span = t["span"]
        if span in used:
            raise ValueError(f"overlapping planned utterances for span {span}")
        used.add(span)
        a = t["ms"]
        b = next((m["ms"] for m in turns if m["ms"] > a), end)
        until_next = [e for e in log if a <= e["ms"] < b]
        held = next((e for e in until_next if e["kind"] == "tool.held"), None)
        release = next(
            (e for e in until_next if e["kind"] == "tool.released" and held and e["ms"] >= held["ms"]),
            None,
        )
        read = next((e for e in until_next if e["kind"] == "input.read" and e.get("role") == "tool"), None)
        voice = [e for e in log if e["kind"] == "audio.first" and e["span"] == span]
        if voice and voice[0]["ms"] < a:
            raise ValueError("audio associated with an undispatched span")
        row.update(
            span=span,
            dispatch_ms=a - planned["end_ms"],
            native_read_ms=read["ms"] - a if read else None,
            audio_ms=voice[0]["ms"] - planned["end_ms"] if voice else None,
            before_next=bool(voice and voice[0]["ms"] < next_start),
            held=held is not None,
            held_ms=release["ms"] - held["ms"] if release and held else None,
            yields=sum(e["kind"] == "yield" for e in until_next),
            previous_continuations=sum(e["kind"] == "session.continued" and e["ms"] < a for e in log),
        )
        expected[span] += len(voice)
    missing = [r for r in rows if r["audio_ms"] is None]
    stats = dict(
        planned=len(rows),
        turns=len(turns),
        unused_dispatch=len(turns) - len(used),
        correct=sum(r["correct"] for r in rows),
        matched_pcm=len(rows) - len(missing),
        before_next=sum(r["before_next"] for r in rows),
        missed_pcm=[r["turn"] for r in missing],
        missed_with_hold=sum(r["held"] for r in missing),
        missed_with_yield=sum(r["yields"] > 0 for r in missing),
        missed_after_continuation=sum(r["previous_continuations"] > 0 for r in missing),
        hold_count=sum(r["held"] for r in rows),
        extra_pcm=sum(max(v - 1, 0) for v in expected.values()),
        window_note="Tool activity is associated by dispatch window. PCM matches the probe text and span. It is not evidence of browser playout.",
    )
    for key in ("audio_ms", "dispatch_ms", "native_read_ms", "held_ms"):
        stats[key] = distribution([row[key] for row in rows])
    return stats, rows, (schedule, metadata["seconds"], metadata["frame_ms"], metadata["pcm_hz"])


def compare(paths, output):
    result, turns = {}, []
    reference = None
    for path in paths:
        info, rows, schedule = audit(path)
        if reference and reference != schedule:
            raise ValueError("different audio schedules")
        if path.name in result:
            raise ValueError("duplicate run name")
        result[path.name] = info
        reference = schedule
        turns.extend(rows)
        print(
            path.name,
            {
                k: info[k]
                for k in (
                    "planned",
                    "correct",
                    "matched_pcm",
                    "before_next",
                    "hold_count",
                    "missed_with_hold",
                )
            },
        )
    output.mkdir(parents=True, exist_ok=True)
    save(output / "delivery.json", result)
    csv_file(output / "turns.csv", turns, list(turns[0]))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, default=Path("artifacts/verification/voice-delivery"))
    args = parser.parse_args()
    compare(args.paths, args.out)
