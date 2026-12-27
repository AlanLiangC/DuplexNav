"""Audit every selected attempt. Preserve the SDK summary beside separate experiment metrics."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path

import numpy as np
from local400.report import report as sdk_report

from evaluation.catalog import FAMILIES, episode
from memory.journal import load, save


def csv_file(path, rows, fields):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def quantile(values, q=0.95):
    return round(float(np.quantile(values, q)), 3) if values else None


def ratio(a, b):
    return a / b if b else None


def rates(rows):
    scored = [r for r in rows if r["status"] == "completed" and r.get("success") is not None]
    success = sum(r["success"] for r in scored)
    earned = sum(r["earned"] for r in scored)
    possible = sum(r["possible"] for r in scored)
    return dict(
        selected=len(rows),
        scored=len(scored),
        successful=success,
        sr=ratio(success, len(scored)),
        earned=earned,
        possible=possible,
        score_fraction=ratio(earned, possible),
    )


def read_events(path: Path):
    if path.exists():
        with path.open() as f:
            for line in f:
                if line.endswith("\n"):
                    yield json.loads(line)


def interaction(events, interventions, row):
    requested = Counter(i.get("expect") for i in interventions)
    expected = {i["command"]["event_id"]: i.get("expect") for i in interventions}
    commands, accepted, latency, change, missed, false_stops = {}, {}, [], [], 0, 0
    stale, committed, inference, vision, unsupported, responses, reissues = set(), [], [], [], 0, 0, []
    uses, holds, waits, hold_delays, frame_drops = [], [], [], [], []
    violations, recovered, pending_recovery, buffered_count = 0, 0, None, 0
    residual, unanswered, unknown, duplicates = 0, 0, 0, 0
    findings, vision_errors, stale_vision = 0, 0, 0
    geometry = []
    locations = Counter()
    round_trips = []
    last_decision = None
    for event in events:
        kind, p, ns = event["kind"], event["payload"], event["wall_monotonic_ns"]
        if kind == "observation.decision":
            last_decision = event["source_observation_id"]
        elif kind == "command.received":
            commands[p["event_id"]] = p["received_ns"]
        elif kind == "command.accepted":
            eid = p["event_id"]
            accepted[eid] = p
            if eid in commands:
                latency.append((ns - commands[eid]) / 1e6)
            if expected.get(eid) in ("ack", "query") and p["intent"] == "hold":
                false_stops += 1
            if p["intent"] in ("replace", "interrupt", "resume"):
                reissues.append((ns, event["sim_time_s"], event["goal_version"]))
                if p["intent"] == "resume" and expected.get(eid) == "resume":
                    pending_recovery = event["goal_version"]
        elif kind == "motion.hold_requested":
            waits.append(ns)
        elif kind == "motion.held":
            holds.append(ns)
            if waits:
                hold_delays.append((ns - waits[-1]) / 1e6)
                waits.clear()
        elif kind == "policy.stats":
            frame_drops.append(p["missing_intervals"])
            buffered_count = p["history_frames"]
        elif kind == "action.discarded":
            t = p["ticket"]
            if any(
                t[k] != event[k]
                for k in ("episode_epoch", "session_id", "goal_version", "source_observation_id")
            ):
                stale.add((t["session_id"], t["goal_version"], t["source_observation_id"]))
            else:
                duplicates += 1
        elif kind == "action.completed":
            # Actions already accepted by the simulator can cross a version change.
            residual += int(p.get("submitted_version", event["goal_version"]) != event["goal_version"])
        elif kind == "action.submitted":
            committed.append((event["session_id"], event["goal_version"], p["source"]))
            ticket = p.get("ticket")
            if (
                ticket
                and any(
                    ticket[k] != event[k]
                    for k in ("episode_epoch", "goal_version", "session_id", "source_observation_id")
                )
                or last_decision is not None
                and p["source"] != last_decision
            ):
                violations += 1
            if pending_recovery == event["goal_version"]:
                recovered += 1
                pending_recovery = None
            for start, t, version in reissues:
                if event["goal_version"] == version:
                    change.append((ns - start) / 1e6)
                    if t is not None and event["sim_time_s"] is not None:
                        uses.append(event["sim_time_s"] - t)
            reissues.clear()
        elif kind == "nav.prediction":
            inference.append(p["latency_ms"])
            if p.get("roundtrip_ms") is not None:
                round_trips.append(p["roundtrip_ms"])
        elif kind == "vision.result":
            vision.append(p["latency_ms"])
            vision_errors += int(bool(p.get("error")))
            stale_vision += int(bool(p.get("stale")))
            unanswered += int(p.get("tool") == "query" and bool(p.get("stale")))
        elif kind == "geometry.estimate":
            geometry.append(p["latency_ms"])
            locations[p.get("estimate", "start")] += 1
            locations["anchor"] += int(p["anchor_match"])
        elif kind == "stage.abandoned":
            locations["abandoned"] += 1
        elif kind == "monitor.reported":
            # "I will keep an eye out" is an acknowledgement, not a visual claim.
            findings += 1
            responses += 1
            unsupported += int(not p.get("frames"))
        elif kind == "dialogue.reply" and p.get("cause") in ("vision", "stalled"):
            responses += 1
            abstained = p.get("text", "").startswith("当前画面无法确认")
            unknown += int(abstained)
            unsupported += int(not p.get("evidence_ids") and not abstained)
    missed = sum(accepted.get(k, {}).get("intent") != "hold" for k, v in expected.items() if v == "hold")
    noncommands = sum(expected.get(k) in ("ack", "query") for k in accepted)
    recovery = requested["resume"]
    fulfilled = any(v.get("intent") == "resume" for v in accepted.values())
    return dict(
        preregistered=len(interventions),
        observed=len(accepted),
        noncommand_false_stops=false_stops,
        noncommands=noncommands,
        false_stop_rate=ratio(false_stops, noncommands),
        holds=requested["hold"],
        missed_holds=missed,
        missed_hold_rate=ratio(missed, requested["hold"]),
        stale_candidates=len(stale) + violations,
        duplicate_discards=duplicates,
        residual_actions=residual,
        submissions=len(committed),
        stale_submissions=violations,
        stale_submission_rate=ratio(violations, len(stale) + violations),
        reached_hold=len(holds),
        hold_boundary_ms_p95=quantile(hold_delays),
        buffered_frames=buffered_count,
        missing_intervals=sum(frame_drops),
        unsupported_visual_replies=unsupported,
        unanswered_stale_queries=unanswered,
        visual_abstentions=unknown,
        monitor_reports=findings,
        visual_replies=responses,
        recovery_requested=recovery,
        recovery_submitted=recovered,
        original_goal_success_after_resume=int(bool(recovery and fulfilled and row.get("success"))),
        command_accept_ms_p95=quantile(latency),
        change_apply_wall_ms_p95=quantile(change),
        change_apply_sim_s_p95=quantile(uses),
        nav_ms_p50=quantile(inference, 0.5),
        nav_ms_p95=quantile(inference),
        nav_roundtrip_ms_p95=quantile(round_trips),
        nav_total_ms=round(sum(inference), 2),
        decisions=len(inference),
        vision_calls=len(vision),
        vision_errors=vision_errors,
        stale_vision=stale_vision,
        vision_ms_p50=quantile(vision, 0.5),
        vision_ms_p95=quantile(vision),
        vision_total_ms=round(sum(vision), 2),
        geometry_calls=len(geometry),
        geometry_ms_p50=quantile(geometry, 0.5),
        geometry_ms_p95=quantile(geometry),
        geometry_total_ms=round(sum(geometry), 2),
        rgb_motion_updates=locations["fused"],
        prior_only_updates=locations["prior"],
        anchor_matches=locations["anchor"],
        search_exhausted=locations["abandoned"],
    )


def progress(goal):
    visits = goal.get("visits") or []
    return dict(
        official_visits=goal.get("completed_stages", goal.get("visited_count")),
        required=goal.get("total_stages", goal.get("required_count")),
        last_visit_s=visits[-1].get("timestamp_s") if visits else None,
    )


def launches(root: Path):
    # An attempt directory is immutable once published. The worker log
    # preserves the original GPU even when a resumed batch uses another sharding.
    result = {}
    for file in root.glob("worker-*.log"):
        with file.open(errors="replace") as f:
            for line in f:
                if m := re.match(r"^(\S+) start (\d+) GPU (\d+) attempt (\d+)", line):
                    result[int(m[2]), int(m[4])] = dict(started=m[1], gpu=int(m[3]))
    return result


def summarize(root: Path, *, final=True, render_sdk=True):
    manifest = load(root / "manifest.json")
    spec = manifest["spec"]
    entries, tasks, rows, failures, attempts, timing, duplex = [], [], [], [], [], [], {}
    gpu_log = launches(root) if final else {}
    for n in spec["episode_ids"]:
        info = episode(n)
        path = root / "episodes" / f"{n:04d}"
        tasks.append(
            dict(
                index=n - 1,
                episode_id=info["sdk_id"],
                scene_id=info["sdk_scene"],
                instruction=info["instruction"],
                task_family=info["family"],
            )
        )
        row = load(path / "summary.json")
        if row is None:
            row = dict(status="not_run")
            if (path / "current.json").exists():
                row = dict(status="unfinished" if final else "pending")
        if row.get("episode_id", info["sdk_id"]) != info["sdk_id"]:
            raise ValueError("mismatched result identity")
        current = dict(
            number=n,
            scene=info["scene"],
            sdk_id=info["sdk_id"],
            family=info["family"],
            status=row["status"],
            success=row.get("success"),
            earned=row.get("earned"),
            possible=row.get("possible"),
            reason=row.get("reason"),
        )
        entries.append(current)
        rows.append({**row, "number": n, "scene": info["scene"], "family": info["family"]})
        if not final:
            continue
        paths = sorted((path / "attempts").glob("[0-9]*"))
        current["attempts"] = len(paths)
        for attempt in paths:
            a = load(attempt / "summary.json", {"status": "unfinished", "reason": "no_final_receipt"})
            attempt_id = int(attempt.name)
            execution = load(attempt / "execution.json", {})
            record = {
                **current,
                **{k: a.get(k) for k in ("status", "success", "reason", "earned", "possible")},
                "attempt": attempt_id,
                "retry": attempt_id > 1,
                "run_id": manifest["run_id"],
                "release": manifest["release"],
                "source_sha256": manifest["source_sha256"],
                "config_sha256": manifest["config_sha256"],
                "policy": spec["policy_profile"],
                "replay_match": a.get("replay_match"),
                "video": (attempt / "playback.mp4").is_file(),
                "restored_export": (attempt / "recovery.json").is_file(),
                "finish_reason": execution.get("finish_reason"),
                **gpu_log.get((n, attempt_id), {}),
                "path": attempt.relative_to(root).as_posix(),
            }
            attempts.append(record)
            events = list(read_events(attempt / "events.jsonl"))
            stats = interaction(events, spec["interventions"], a)
            timing.append(dict(number=n, attempt=record["attempt"], **stats))
            if spec["mode"] == "duplex_lab":
                duplex[f"{n}/{attempt.name}"] = stats
            if not a.get("success"):
                stage = [e for e in events if e["kind"] == "stage.stop_candidate"]
                snap = load(attempt / "state.json", {})
                goal = load(attempt / "metrics.json", {}).get("goal_progress", {})
                failures.append(
                    dict(
                        **record,
                        last_candidate_stage=stage[-1]["payload"]["stage"] + 1 if stage else None,
                        **progress(goal),
                        last_sim_s=a["steps"] / 50 if a.get("steps") else snap.get("sim_time_s"),
                        goal_version=snap.get("goal_version"),
                    )
                )
    counts = Counter(r["status"] for r in rows)
    families = {f: rates([r for r in rows if r["family"] == f]) for f in FAMILIES}
    scenes = {s: rates([r for r in rows if r["scene"] == s]) for s in sorted({r["scene"] for r in rows})}
    valid = [r["sr"] for r in families.values() if r["sr"] is not None]
    body = dict(
        mode=spec["mode"],
        profile=spec["policy_profile"],
        stop_rule=spec.get("stop_rule", "verified") if spec["policy_profile"] == "duplex" else None,
        room_search=spec.get("room_search", False),
        counts=counts,
        micro=rates(rows),
        macro_sr=sum(valid) / 6 if len(valid) == 6 else None,
        observed_family_macro_sr=sum(valid) / len(valid) if valid else None,
        by_family=families,
        by_scene=scenes,
        abstract=[e for e in entries if e["family"] == "abstract"],
    )
    if final:
        body["attempt_count"] = len(attempts)
        body["retry_count"] = sum(max(0, e["attempts"] - 1) for e in entries)
        body["attempt_status"] = Counter(a["status"] for a in attempts)
        body["termination_reasons"] = Counter(r.get("reason") or r["status"] for r in rows)
        body["replay_matching"] = sum(a.get("replay_match") is True for a in attempts)
        body["videos"] = sum(a["video"] for a in attempts)
        body["restored_exports"] = sum(a["restored_export"] for a in attempts)
        sample = np.asarray(
            [(v["successful"], v["scored"]) for v in scenes.values() if v["scored"]], dtype=int
        )
        if len(sample) > 1:
            rng = np.random.default_rng(spec["seed"])
            boot = sample[rng.integers(0, len(sample), size=(5000, len(sample)))].sum(axis=1)
            body["scene_bootstrap_sr_95"] = np.quantile(boot[:, 0] / boot[:, 1], [0.025, 0.975]).tolist()
        cols = [
            "number",
            "sdk_id",
            "scene",
            "family",
            "status",
            "success",
            "earned",
            "possible",
            "reason",
            "attempt",
            "path",
            "gpu",
            "started",
            "retry",
            "restored_export",
            "video",
            "replay_match",
            "finish_reason",
            "run_id",
            "policy",
            "release",
            "source_sha256",
            "config_sha256",
        ]
        csv_file(root / "attempts.csv", attempts, cols)
        csv_file(
            root / "failures.csv",
            failures,
            cols
            + [
                "last_candidate_stage",
                "official_visits",
                "required",
                "last_visit_s",
                "goal_version",
                "last_sim_s",
            ],
        )
        csv_file(root / "timing.csv", timing, list(timing[0]) if timing else ["number", "attempt"])
        if duplex:
            save(root / "interaction.json", duplex)
        # Keep the original SDK renderer and summary formulas, including partial credit.
        if render_sdk:
            sdk_report(root, tasks)
    csv_file(root / "execution.csv", entries, list(entries[0]))
    save(root / "analysis.json", body)
    return body
