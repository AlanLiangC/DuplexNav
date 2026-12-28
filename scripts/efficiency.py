"""Recompute the published Home10 timing snapshot from existing logs, without running a model."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

from scripts.report import csv_rows, ensure, read, verified

# Blocking calls made by the frozen DuplexPolicy and Supervisor. Observer jobs run in parallel.
SYNC_TOOLS = {"stop", "floor", "approach", "origin", "relocalize"}


def distribution(values):
    ensure(len(values) and np.isfinite(values).all() and min(values) >= 0, "missing or invalid times")
    p50, p95, p99 = np.quantile(values, [0.5, 0.95, 0.99], method="linear")
    return dict(
        n=len(values),
        mean=round(sum(values) / len(values), 4),
        p50=round(float(p50), 4),
        p95=round(float(p95), 4),
        p99=round(float(p99), 4),
    )


def worker_seconds(root, gpus, begin, end):
    """Pair starts and terminal log entries within the same worker and attempt."""
    durations = {}
    for worker, gpu in enumerate(gpus):
        path = root / f"worker-{worker}.log"
        pending = None
        for line in path.read_text(encoding="utf-8").splitlines():
            if not re.match(r"^\d{4}-\d\d-\d\dT", line):
                continue  # tracebacks and simulator output
            stamp, first, second, *rest = line.split()
            t = datetime.fromisoformat(stamp)
            ensure(begin <= t <= end, f"time outside batch in {path}")
            if first == "start":
                ensure(
                    pending is None and rest == ["GPU", str(gpu), "attempt", "0001"], f"bad start in {path}"
                )
                pending = (int(second), t)
                continue
            n = int(first)
            ensure(
                pending and n == pending[0] and n not in durations and t > pending[1], f"bad end in {path}"
            )
            if second == "unscored":
                # LightNav #029 was re-exported from the original session after termination.
                recovery = root / "episodes" / f"{n:04d}" / "attempts/0001/recovery.json"
                ensure(read(recovery)["same_attempt"] is True, f"new attempt in {recovery}")
            else:
                ensure(second == "completed", f"incomplete #{n} in {path}")
            durations[n] = (t - pending[1]).total_seconds()
            pending = None
        ensure(pending is None, f"missing end in {path}")
    return durations


def records(folder, name, audit):
    data = (folder / name).read_bytes()
    ensure(hashlib.sha256(data).hexdigest() == audit[name + "_sha256"], f"changed {folder / name}")
    return map(json.loads, data.splitlines())


def decision_times(decisions, events):
    # The action completion record repeats the inference ID and has no policy_s.
    waits = [(d["frame_step"], 1000 * d["policy_s"]) for d in decisions if "policy_s" in d]
    steps, checks = [], Counter()
    for event in events:
        if event["kind"] == "observation.decision":
            steps.append(event["step_id"])
        elif event["kind"] == "vision.result" and event["payload"]["tool"] in SYNC_TOOLS:
            checks[event["step_id"]] += 1
    ensure(steps == [step for step, _ in waits] and len(set(steps)) == len(steps), "decision mismatch")
    ensure(checks.keys() <= set(steps), "unmatched synchronous check")
    return [(ms, checks[step]) for step, ms in waits]


def batch(root, info, rows, audits):
    manifest, status = read(root / "manifest.json"), read(root / "status.json")
    gpus = status["gpus"]
    ensure(status["status"] == "completed" and status["returncodes"] == [0] * len(gpus), root.name)
    begin, end = map(datetime.fromisoformat, (manifest["created"], status["updated"]))
    elapsed = (end - begin).total_seconds()
    wall = worker_seconds(root, gpus, begin, end)
    ensure(set(wall) == {int(r["number"]) for r in rows}, f"incomplete worker logs for {root.name}")
    sessions, waits, grouped = [], [], defaultdict(list)
    for row in rows:
        number = int(row["number"])
        audit = audits[root.name, number]
        folder = root / "episodes" / f"{number:04d}" / "attempts/0001"
        ensure(row["attempts"] == "1", f"retry in {root.name} #{number}")
        pairs = decision_times(
            records(folder, "decisions.jsonl", audit), records(folder, "events.jsonl", audit)
        )
        ensure(len(pairs) == int(audit["sdk_decisions"]) == int(row["decisions"]), f"bad count in {folder}")
        sessions.append(float(row["policy_session_s"]))
        for ms, n in pairs:
            waits.append(ms)
            grouped[n].append(ms)
    metrics = info["latency_and_metrics"]
    successes = sum(int(row["success"]) for row in rows)
    wait_s = sum(waits) / 1000
    session_s = sum(sessions)
    ensure(session_s > 0, f"missing session time in {root.name}")
    result = dict(
        source_sha256=info["source_sha256"],
        start=begin.isoformat(timespec="milliseconds"),
        end=end.isoformat(timespec="milliseconds"),
        worker_gpus=gpus,
        elapsed_s=elapsed,
        episodes=len(rows),
        successes=successes,
        episodes_per_h=round(len(rows) * 3600 / elapsed, 4),
        successes_per_h=round(successes * 3600 / elapsed, 4),
        worker_s=distribution(list(wall.values())),
        session_s=distribution(sessions),
        decision_ms=distribution(waits),
        decision_s_per_episode=round(wait_s / len(rows), 4),
        decision_pct_of_session=round(100 * wait_s / session_s, 4),
        nav_ms=metrics["nav_ms"],
        vision_ms=metrics["vision_ms"],
        history_frames=info["checks"]["history_frames"],
    )
    if info["profile"] == "duplex":
        tools = info["vision_tools"]
        ensure(
            sum(k * len(v) for k, v in grouped.items()) == sum(tools.get(t, 0) for t in SYNC_TOOLS),
            "synchronous check count differs from comparison",
        )
        result["vision_tools"] = tools
        result["decision_ms_by_sync_checks"] = {
            k: dict(**distribution(values), total_s=round(sum(values) / 1000, 6))
            for k, values in sorted(grouped.items())
        }
    return result


def snapshot(runs, verification):
    archive = verification / "archive"
    comparison, _, rows = verified(runs, verification / "home10", [archive])
    audits = {(a["run"], int(a["number"])): a for a in csv_rows(archive / "checksums.csv")}
    result = {}
    for name, info in comparison["runs"].items():
        result[name] = batch(runs / name, info, [r for r in rows if r["run"] == name], audits)
    turns = [r for r in csv_rows(verification / "interactions/turns.csv") if r["group"] == "text"]
    text = {k: distribution([float(r[k]) for r in turns]) for k in ("accept_ms", "receipt_to_effect_ms")}
    soak = read(verification / "soak-immediate/summary.json")
    load = {k: soak[k] for k in ("elapsed_s", "readings", "nav_round_trip_ms", "vision_round_trip_ms")}
    load["gpu"] = {
        i: dict(peak_mib=v["peak_mb"], utilization_p50_pct=v["utilization"]["p50"])
        for i, v in soak["gpu"].items()
    }
    return dict(home10=result, text=text, soak=load)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=Path("artifacts/runs/home10_eval"))
    parser.add_argument("--verification", type=Path, default=Path("artifacts/verification"))
    args = parser.parse_args()
    print(json.dumps(snapshot(args.runs, args.verification), indent=2, allow_nan=False))
