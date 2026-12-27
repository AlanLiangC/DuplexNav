"""Reconcile policy.stats with recorded frames, after the SDK has exported a run.

The policy never reads the trajectory. A gap adjacent to a decision can include
inference, simulator settling and the beginning of a submitted action. Do not
count these gaps as confirmed idle time or as dropped video packets.
"""

from __future__ import annotations

import argparse
import math
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import numpy as np

from evaluation.reports import csv_file, read_events
from memory.journal import load, save


def gaps(rows, decisions, interval=0.1):
    """Count the sampling intervals missing between *neighboring* observations."""
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("expected positive waypoint_dt_s")
    if not rows:
        raise ValueError("episode has no observations")
    if not set(decisions) <= {step for step, _ in rows}:
        raise ValueError("decision absent from evidence store")
    for (a, x), (b, y) in zip(rows, rows[1:], strict=False):
        if b <= a or y < x:
            raise ValueError("nonmonotonic observation")
        missing = round((y - x) / interval) - 1
        if missing > 0:
            if a in decisions:
                where = "after_decision"
            elif b in decisions:
                where = "before_decision"
            else:
                where = "between_progress"
            yield dict(start=a, end=b, missing=missing, where=where)


def audit(root: Path, out: Path, dt=0.1):
    manifest = load(root / "manifest.json")
    profile = manifest["spec"]["policy_profile"]
    if profile not in {"lightnav_progress", "duplex", "duplex_spatial"}:
        raise ValueError("this comparison requires a progress stream")
    totals = Counter()
    points, episodes = [], []
    for row in manifest["selection"]:
        n = row["number"]
        p = root / "episodes" / f"{n:04d}"
        attempt = load(p / "current.json", {})["attempt"]
        folder = p / "attempts" / f"{attempt:04d}"
        stats, decisions = None, set()
        for e in read_events(folder / "events.jsonl"):
            if e["kind"] == "policy.stats":
                stats = e["payload"]
            if e["kind"] == "observation.decision":
                decisions.add(e["step_id"])
        if stats is None or not decisions:
            raise ValueError(f"missing evidence for #{n}")
        db = (folder / "episode.sqlite").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(db, uri=True)) as conn:
            rows = conn.execute("SELECT step,sim_s FROM observations ORDER BY step").fetchall()
        lapses = list(gaps(rows, decisions, dt))
        counts = Counter(
            observations=len(rows),
            decisions=len(decisions),
            buffered=stats["history_frames"],
            gaps=len(lapses),
            missing_intervals=stats["missing_intervals"],
            after_decision=0,
            before_decision=0,
            between_progress=0,
            within_5cm=0,
        )
        if sum(g["missing"] for g in lapses) != counts["missing_intervals"]:
            raise ValueError(f"observations disagree with policy.stats for #{n}")
        if lapses:
            track = np.loadtxt(
                folder / "trajectory.csv", delimiter=",", skiprows=1, usecols=(0, 2, 3), ndmin=2
            )
            if not len(track) or not np.all(np.diff(track[:, 0]) > 0):
                raise ValueError(f"unusable SDK track for #{n}")
            for gap in lapses:
                a, b = np.searchsorted(track[:, 0], [max(1, gap["start"]), gap["end"]])
                if b >= len(track) or track[b, 0] != gap["end"] or track[a, 0] != max(1, gap["start"]):
                    raise ValueError(f"gap outside trajectory for #{n}")
                excursion = np.max(np.linalg.norm(track[a : b + 1, 1:] - track[a, 1:], axis=1))
                counts[gap["where"]] += gap["missing"]
                if excursion <= 0.05:
                    counts["within_5cm"] += gap["missing"]
                points.append(
                    dict(number=n, attempt=attempt, **gap, xy_excursion_m=round(float(excursion), 5))
                )
        episodes.append(dict(number=n, attempt=attempt, **counts))
        totals.update(counts)
    if not episodes:
        raise ValueError("empty panel")
    output = out / root.name
    output.mkdir(parents=True, exist_ok=True)
    summary = dict(run=root.name, profile=profile, waypoint_dt_s=dt, episodes=len(episodes), **totals)
    save(output / "frames.json", summary)
    csv_file(output / "frames.csv", episodes, list(episodes[0]))
    csv_file(
        output / "gaps.csv",
        points,
        ["number", "attempt", "start", "end", "missing", "where", "xy_excursion_m"],
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, default=Path("artifacts/verification/audit"))
    parser.add_argument("--dt", type=float, default=0.1)
    args = parser.parse_args()
    for root in args.runs:
        print(audit(root, args.out, args.dt))
