"""Pair text, PCM and browser streams with the same untouched Home10 tasks.

Align on captured sample positions, never on ASR text or predicted intent. Use
the host monotonic clock across processes. Browser times stay on the client.
Intent recognition, physical boundaries and original task scores are separate.
"""

from __future__ import annotations

import argparse
import copy
import re
from collections import Counter
from pathlib import Path

from evaluation.reports import csv_file, interaction, quantile, rates, ratio, read_events
from evaluation.runner import RUNS
from memory.journal import load, save


def ns(event):
    return event["wall_monotonic_ns"]


def delta(a, b):
    return round((ns(b) - ns(a)) / 1e6, 2) if a and b else None


def first(events, kind, **payload):
    return next(
        (
            e
            for e in events
            if e["kind"] == kind and all(e["payload"].get(k) == v for k, v in payload.items())
        ),
        None,
    )


def align(plan, trace, audio):
    """Assign every VAD onset to at most one non-overlapping source clip.

    400 ms of onset tolerance allows for the recognizer's leading pad and
    browser resampling. Ambiguous, missing or split speech is kept as a miss.
    """
    starts, ends = {}, {}
    for e in trace.get("client_events", []):
        if e["kind"] in ("clip.start", "clip.end"):
            (starts if e["kind"] == "clip.start" else ends)[e["name"]] = e
    used = set()
    pairs = {}
    for row in plan:
        name = row["command"]["event_id"]
        start, end = starts.get(name), ends.get(name)
        if not start or not end:
            continue
        lo, hi = start["frame"] * 80 - 400, end["frame"] * 80 + 160
        candidates = [e for e in audio if e["kind"] == "user.text" and lo <= e["payload"]["from_ms"] < hi]
        match = dict(
            frame=start["frame"],
            clip_after=start["after"],
            sha256=start["sha256"],
            captured_spans=len(candidates),
        )
        pairs[name] = match
        if len(candidates) != 1:
            continue
        final = candidates[0]
        span = final["payload"]["span"]
        if span in used:
            continue
        used.add(span)
        begin = first(audio, "speech.begin", span=span)
        ended = first(audio, "speech.end", span=span)
        dispatch = first(audio, "voice.dispatched", span=span)
        if dispatch:
            match.update(
                event_id=dispatch["payload"]["event_id"],
                span=span,
                recognized=final["payload"]["text"],
                vad_onset_to_dispatch_ms=delta(begin, dispatch),
                vad_end_to_dispatch_ms=delta(ended, dispatch),
                begin_ns=ns(begin) if begin else None,
                asr_to_dispatch_ms=delta(final, dispatch),
            )
    return pairs


def per_turn(row, events, audio, match, *, trace):
    cmd = row["command"]
    name, expected = cmd["event_id"], row["expect"]
    eid = match.get("event_id") if trace else name
    turn = dict(
        name=name,
        expected=expected,
        text=cmd["text"],
        requested_after=row["after_action"],
        offset_ms=row["offset_ms"],
        **match,
    )
    received = first(events, "command.received", event_id=eid) if eid else None
    accepted = first(events, "command.accepted", event_id=eid) if eid else None
    if not accepted or not received:
        return dict(turn, intent=None, correct=False, applied=False, missing=True)
    command = accepted["payload"]
    prior = events[events.index(received) - 1]
    during = events[events.index(received) : events.index(accepted) + 1]
    after = events[events.index(received) :]
    same = []
    for e in after:
        if e["goal_version"] > accepted["goal_version"]:
            break
        if e["goal_version"] == accepted["goal_version"]:
            same.append(e)
    submitted = first(same, "action.submitted")
    boundary = first(same, "motion.held")
    intent = command["intent"]
    passive = expected in ("query", "ack", "monitor", "append")
    invariant = all(prior[k] == accepted[k] for k in ("goal_version", "session_id"))
    start = {"wall_monotonic_ns": received["payload"]["received_ns"]}
    stop = bool(first(during, "motion.hold_requested"))
    application = boundary if expected == "hold" else accepted if passive else submitted
    ack = first(audio, "reply.started", seq=accepted["seq"])
    answer = first(during, "dialogue.reply")
    origin = {"wall_monotonic_ns": match["begin_ns"]} if match.get("begin_ns") else None
    correct = intent == expected
    turn.update(
        event_id=eid,
        missing=False,
        intent=intent,
        correct=correct,
        version=accepted["goal_version"],
        retained_session=invariant,
        active_action_count=sum(e["kind"] == "action.submitted" for e in events if ns(e) < ns(received)),
        received_sim_s=received["sim_time_s"],
        reply_has_evidence=bool(answer and answer["payload"].get("evidence_ids")),
        triggered_hold=stop,
        residual_at_hold=any(
            e["kind"] == "motion.hold_requested" and e["payload"]["residual"] for e in during
        ),
        applied=bool(correct and application and (not passive or invariant)),
        accept_ms=delta(start, accepted),
        hold_ms=delta(start, boundary) if expected == "hold" else None,
        receipt_to_effect_ms=delta(start, application),
        vad_onset_to_effect_ms=delta(origin, application),
        receipt_to_reply_ms=delta(start, ack),
        effect_sim_s=application["sim_time_s"] if application else None,
    )
    return turn


def measure(path, plan, *, trace=None):
    manifest = load(path / "manifest.json")
    spec = manifest["spec"]
    if spec["mode"] != "duplex_lab" or len(spec["episode_ids"]) != 1:
        raise ValueError(f"not an isolated intervention: {path}")
    number = spec["episode_ids"][0]
    episode = path / "episodes" / f"{number:04d}"
    attempt = load(episode / "current.json")["attempt"]
    folder = episode / "attempts" / f"{attempt:04d}"
    row = load(folder / "summary.json")
    state = load(folder / "state.json")
    if not row or not state or row["status"] not in {"ended", "completed"}:
        raise ValueError(f"incomplete trial: {path}")
    # A timeout/cancellation deliberately has no original task score. Preserve
    # the trial in every intervention denominator, including failed recoveries.
    if row["status"] == "completed" and row.get("replay_match") is not True:
        raise ValueError(f"incomplete trial or replay mismatch: {path}")
    events = list(read_events(folder / "events.jsonl"))
    audio = list(read_events(folder / "audio-events.jsonl"))
    if trace and (trace["run_id"] != path.name or trace["protocol"] != plan or trace["number"] != number):
        raise ValueError(f"mismatched client trace: {path}")
    pairs = align(plan, trace, audio) if trace else {}
    turns = [
        per_turn(item, events, audio, pairs.get(item["command"]["event_id"], {}), trace=trace)
        for item in plan
    ]
    remap = copy.deepcopy(plan)
    for item, turn in zip(remap, turns, strict=True):
        if turn.get("event_id"):
            item["command"]["event_id"] = turn["event_id"]
    summary = interaction(events, remap, row)
    home = first(events, "observation.decision")["source_observation_id"]
    relocations = [e["payload"] for e in events if e["kind"] == "task.relocation"]
    noncmd = [t for t in turns if t["expected"] in ("ack", "query")]
    false_stops = sum(bool(t.get("triggered_hold")) for t in noncmd)
    signature = {k: spec[k] for k in ("policy_profile", "seed", "observer", "arc_limit_m")}
    identity = dict(
        number=number,
        run_id=path.name,
        attempt=attempt,
        signature=signature,
        source_sha256=manifest.get("source_sha256"),
        version=manifest.get("release"),
        model_inputs=trace["source"] if trace else "text" if plan else "control",
    )
    missed = sum(t["expected"] == "hold" and not t["applied"] for t in turns)
    observed = {t["event_id"] for t in turns if t.get("event_id")}
    extra = [
        e["payload"]["event_id"]
        for e in events
        if e["kind"] == "command.accepted" and e["payload"]["event_id"] not in observed
    ]
    accepted_seq = {e["seq"] for e in events if e["kind"] == "command.accepted"}
    duplicate_feed = sum(
        (
            Counter(
                e["seq"] for e in (trace or {}).get("client_events", []) if e["kind"] == "command.accepted"
            )
            - Counter(accepted_seq)
        ).values()
    )
    return dict(
        **identity,
        official=row,
        metrics=summary,
        turns=turns,
        extra_commands=extra,
        sim_duration_s=events[-1]["sim_time_s"],
        wall_duration_ms=delta(events[0], events[-1]),
        duplicate_client_receipts=duplicate_feed,
        original_anchor_preserved=home == state["home_anchor"]
        and all(p["home_anchor"] == home for p in relocations),
        separate_resume_anchors=[p["anchor"] != home for p in relocations],
        relocalization=[p["result"] for p in relocations],
        monitor_count=len(state["monitors"]),
        motion_false_stops=false_stops,
        noncommands=len(noncmd),
        missed_hold_boundaries=missed,
        correct=sum(t["correct"] for t in turns),
        applied=sum(t["applied"] for t in turns),
        playback_confirmed=sum(
            e["kind"] == "playback.drained" and bool(e["payload"].get("heard_text")) for e in audio
        ),
        playback_cut=sum(
            e["kind"] == "playback.flushed" and e["payload"].get("dropped_ms", 0) > 0 for e in audio
        ),
    )


def aggregate(rows):
    turns = [t for row in rows for t in row["turns"]]

    def total(key):
        return sum(row[key] for row in rows)

    def metric(key):
        return sum(row["metrics"][key] for row in rows)

    def latency(key):
        xs = [t[key] for t in turns if t.get(key) is not None]
        return dict(n=len(xs), p50=quantile(xs, 0.5), p95=quantile(xs))

    return dict(
        original_score=rates([r["official"] for r in rows]),
        outcomes=Counter(r["official"]["reason"] for r in rows),
        expected=len(turns),
        classified=total("correct"),
        applied=total("applied"),
        unmatched=sum(len(row["extra_commands"]) for row in rows),
        false_stops=total("motion_false_stops"),
        noncommands=total("noncommands"),
        missed_holds=total("missed_hold_boundaries"),
        holds=metric("holds"),
        false_stop_rate=ratio(total("motion_false_stops"), total("noncommands")),
        hold_miss_rate=ratio(total("missed_hold_boundaries"), metric("holds")),
        original_success_after_resume=metric("original_goal_success_after_resume"),
        requested_resumes=metric("recovery_requested"),
        resumes_with_new_submission=metric("recovery_submitted"),
        stale_commits=metric("stale_submissions"),
        invalid_candidates=metric("stale_candidates"),
        residual_actions=metric("residual_actions"),
        unsupported_visual=metric("unsupported_visual_replies"),
        visual_replies=metric("visual_replies"),
        stale_questions=metric("unanswered_stale_queries"),
        home_anchor_violations=sum(not r["original_anchor_preserved"] for r in rows),
        duplicate_client_receipts=total("duplicate_client_receipts"),
        playback_drained=total("playback_confirmed"),
        playback_cut=total("playback_cut"),
        latency={
            k: latency(k)
            for k in (
                "accept_ms",
                "hold_ms",
                "vad_onset_to_dispatch_ms",
                "vad_end_to_dispatch_ms",
                "asr_to_dispatch_ms",
                "receipt_to_reply_ms",
                "receipt_to_effect_ms",
                "vad_onset_to_effect_ms",
            )
        },
    )


def analyze(args):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,28}", args.tag):
        raise ValueError("invalid trial tag")
    grouped = {"control": [], "text": [], "question": []}
    streams = {tag: directory for tag, directory in (x.split("=", 1) for x in args.audio)}
    if set(streams) & grouped.keys() or len(streams) != len(args.audio):
        raise ValueError("choose unique group names")
    for f in sorted(args.protocol.glob("*.json")):
        number = int(f.stem)
        plan = load(f)
        control = measure(args.root / f"lab-control-{number}-{args.tag}", [])
        text = measure(args.root / f"lab-text-{number}-{args.tag}", plan)
        grouped["control"].append(control)
        grouped["text"].append(text)
        if number == 341:
            grouped["question"].append(
                measure(
                    args.root / f"lab-question-341-{args.tag}",
                    load(args.protocol.parent / "origin-question.json"),
                )
            )
        for tag, directory in streams.items():
            trace = load(Path(directory) / f.name)
            if not trace or trace.get("status") not in {"ended", "completed"}:
                raise ValueError(f"missing or incomplete {tag} #{number}")
            grouped.setdefault(tag, []).append(measure(args.root / trace["run_id"], plan, trace=trace))
    controls = {r["number"]: r for r in grouped["control"]}
    table = []
    for tag, rows in grouped.items():
        for row in rows:
            base = controls[row["number"]]
            if (
                base["signature"] != row["signature"]
                or base["version"] != row["version"]
                or base["official"]["episode_id"] != row["official"]["episode_id"]
            ):
                raise ValueError(f"pair mismatch: {row['run_id']}")
            paired = {}
            for key in ("decisions", "nav_roundtrip_ms_p95", "nav_ms_p95", "vision_calls"):
                a, b = row["metrics"][key], base["metrics"][key]
                paired[key] = round(a - b, 3) if None not in (a, b) else None
            row["difference_vs_control"] = paired
            table.extend(
                dict(group=tag, number=row["number"], run_id=row["run_id"], **t) for t in row["turns"]
            )
    args.out.mkdir(exist_ok=True, parents=True)
    report = {"totals": {k: aggregate(v) for k, v in grouped.items()}, "groups": grouped}
    save(args.out / "results.json", report)
    csv_file(args.out / "turns.csv", table, list(dict.fromkeys(k for t in table for k in t)))
    for key, total in report["totals"].items():
        print(
            key,
            total["classified"],
            "/",
            total["expected"],
            "intent matches,",
            total["applied"],
            "applied,",
            total["stale_commits"],
            "stale submissions,",
            total["original_score"]["successful"],
            "/",
            total["original_score"]["scored"],
            "original tasks",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, default=Path("configs/interventions"))
    parser.add_argument("--root", type=Path, default=RUNS / "duplex_lab")
    parser.add_argument("--tag", default="s42")
    parser.add_argument("--out", type=Path, default=Path("artifacts/verification/interactions"))
    parser.add_argument("--audio", action="append", default=[], metavar="NAME=DIRECTORY")
    analyze(parser.parse_args())
