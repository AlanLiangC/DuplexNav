"""Analyze recorded script interventions after a trial has ended.

Event times are monotonic wall times on the simulator host. The SDK trajectory
is opened separately here for post-run residual displacements only.
"""

from __future__ import annotations

import argparse
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from evaluation.compare import distribution
from evaluation.interactions import first, measure
from evaluation.reports import csv_file, rates, read_events
from evaluation.runner import RUNS
from memory.journal import load, save


def residual(trajectory, start, end):
    """Distance between the last published frame at reception and HELD."""
    if trajectory is None or start is None or end is None or end < start:
        return None
    lo, hi = np.searchsorted(trajectory[:, 0], [start, end]).clip(0, len(trajectory) - 1)
    return round(float(np.linalg.norm(trajectory[hi, 2:4] - trajectory[lo, 2:4])), 4)


def arm_stats(arm, records, holds):
    def total(field):
        return sum(r[field] for r in records)

    return dict(
        arm=arm,
        original=rates(records),
        wall_s=distribution([r["wall_s"] for r in records]),
        travel_m=distribution([r["travel_m"] for r in records]),
        reasons=Counter(r["reason"] for r in records),
        holds_planned=sum(h["positive"] for h in holds),
        holds_received=sum(h["positive"] and h["received"] for h in holds),
        holds_applied=sum(h["positive"] and h["applied"] for h in holds),
        late_stops=sum(h["positive"] and not h["applied"] and h["received"] for h in holds),
        hold_ms=distribution([h["ms"] for h in holds if h["positive"]]),
        hold_sim_s=distribution([h["sim_s"] for h in holds if h["positive"]]),
        residual_displacement_m=distribution([h["residual_m"] for h in holds if h["positive"]]),
        injected_false_holds=total("false_holds"),
        noncommands=total("noncommands"),
        holds_at_boundary=total("reached_hold"),
        stale_discarded=total("stale_discarded"),
        stale_submitted=total("stale_submitted"),
        navigation_queries=total("navigation_queries"),
        home_preserved=total("home_preserved"),
        stage_two_reached=total("stage_two_reached"),
        restored_at_second=total("restored_at_second"),
        reissued_at_first=total("reissued_at_first"),
        recovered=total("recovered"),
    )


def trial(folder, item, source):
    m = load(folder / "manifest.json")
    if m["source_sha256"] != source or m["spec"]["episode_ids"] != [item["number"]]:
        raise ValueError("different intervention source or episode")
    result = measure(folder, m["spec"]["interventions"])
    base = folder / "episodes" / f"{item['number']:04d}" / "attempts" / f"{result['attempt']:04d}"
    events = list(read_events(base / "events.jsonl"))
    sidecar = base / "trajectory.csv"
    traj = np.loadtxt(sidecar, delimiter=",", skiprows=1, ndmin=2) if sidecar.is_file() else None
    metrics = load(base / "metrics.json", {})
    holds = []
    noncommands = false_stops = 0
    for t in result["turns"]:
        name = t["name"]
        if t["expected"] in {"ack", "query"} and not t.get("missing"):
            noncommands += 1
            # The pause-all arm explicitly pairs each noncommand with a hold.
            extra = "extra" + name.removeprefix("input") + "-stop"
            false_stops += int(
                t["triggered_hold"] or any(x["name"] == extra and x["applied"] for x in result["turns"])
            )
        if t["expected"] != "hold":
            continue
        receipt = first(events, "command.received", event_id=name)
        held = None
        if receipt:
            for e in events[events.index(receipt) :]:
                if e["kind"] == "motion.held":
                    held = e
                    break
                if e["kind"] in {"action.submitted", "episode.ended", "task.resumed"}:
                    break
        a, b = (receipt or {}).get("step_id"), (held or {}).get("step_id")
        sim = round(held["sim_time_s"] - receipt["sim_time_s"], 4) if held else None
        moves = (
            [
                e["payload"]["action"]
                for e in events[: events.index(receipt)]
                if e["kind"] == "action.submitted"
            ]
            if receipt
            else []
        )
        last = moves[-1] if moves and isinstance(moves[-1], dict) else {}
        pts = last.get("parameters", {}).get("points", [])
        length = (
            sum(math.dist(p[:2], q[:2]) for p, q in zip([[0, 0], *pts], pts, strict=False)) if pts else None
        )
        holds.append(
            dict(
                **item,
                key=name,
                positive=not name.startswith("extra"),
                received=bool(receipt),
                applied=t["applied"],
                pending=bool(t.get("residual_at_hold")),
                ms=t.get("hold_ms"),
                sim_s=sim,
                from_step=a,
                boundary_step=b,
                requested_arc_m=length,
                residual_m=residual(traj, a, b),
            )
        )
    second = first(events, "command.received", event_id="stage-stop")
    recovery = first(events, "command.received", event_id="stage-go")
    after = events[events.index(recovery) :] if recovery else []
    resumed = first(after, "task.resumed", stage=1)
    replaced = first(after, "task.activated", stage=0)
    first_motion = first(after, "action.submitted")
    row = result["official"]
    stats = result["metrics"]
    recorded = dict(
        **item,
        attempt=result["attempt"],
        status=row["status"],
        reason=row["reason"],
        success=row.get("success"),
        earned=row.get("earned"),
        possible=row.get("possible"),
        travel_m=metrics.get("TL_m"),
        wall_s=round(result["wall_duration_ms"] / 1000, 3),
        navigation_queries=stats["decisions"],
        home_preserved=result["original_anchor_preserved"],
        noncommands=noncommands,
        false_holds=false_stops,
        reached_hold=stats["reached_hold"],
        stale_discarded=stats["stale_candidates"] - stats["stale_submissions"],
        stale_submitted=stats["stale_submissions"],
        stage_two_reached=bool(second),
        restored_at_second=bool(resumed),
        reissued_at_first=bool(replaced),
        recovered=bool(second and first_motion and row["success"]),
    )
    return recorded, holds


def matched(records, holds):
    """Keep the full panels in arms, and condition paired deltas on shared triggers."""

    def compare(left, right, a, b, fields):
        shared = sorted(a.keys() & b.keys())
        deltas = {}
        for field in fields:
            values = [
                b[k][field] - a[k][field]
                for k in shared
                if a[k].get(field) is not None and b[k].get(field) is not None
            ]
            deltas[field] = distribution(values)
        return dict(before=left, after=right, n=len(shared), keys=shared, delta=deltas)

    def triggered(arm):
        return {(r["number"], r["key"]): r for r in holds.get(arm, []) if r["positive"] and r["applied"]}

    def panels(arm):
        return {
            r["number"]: r
            for r in records.get(arm, [])
            if r["stage_two_reached"] or (arm in {"classify", "pauseall"} and r["noncommands"] == 2)
        }

    results = []
    for a, b in [("arc025", "arc055"), ("arc055", "arc090"), ("arc025", "arc090")]:
        results.append(compare(a, b, triggered(a), triggered(b), ("ms", "sim_s", "residual_m")))
    for a, b in [("pauseall", "classify"), ("resend", "remember")]:
        results.append(
            compare(
                a,
                b,
                panels(a),
                panels(b),
                ("success", "earned", "wall_s", "travel_m", "navigation_queries", "false_holds"),
            )
        )
    return results


def analyze(folder: Path, *, partial=False):
    plan = load(folder / "plan.json")
    records, holds = defaultdict(list), defaultdict(list)
    pending = []
    for item in plan["runs"]:
        path = RUNS / "duplex_lab" / item["run_id"]
        if load(path / "status.json", {}).get("status") not in {"completed", "ended"}:
            pending.append(item["run_id"])
            continue
        r, h = trial(path, item, plan["source_sha256"])
        arm = item["arm"]
        records[arm].append(r)
        holds[arm].extend(h)
    if pending and not partial:
        raise RuntimeError(f"{len(pending)} uncompleted runs; use --partial to inspect progress")
    stats = {arm: arm_stats(arm, records[arm], holds[arm]) for arm in sorted(records)}
    result = dict(
        arms=stats, pending=pending, source_sha256=plan["source_sha256"], matched=matched(records, holds)
    )
    for key, groups in (("trials", records), ("holds", holds)):
        rows = [r for g in groups.values() for r in g]
        if rows:
            csv_file(folder / (key + ".csv"), rows, list(rows[0]))
    save(folder / "results.json", result)
    for a, s in stats.items():
        print(
            a,
            s["original"]["successful"],
            "/",
            s["original"]["selected"],
            "hold",
            s["holds_applied"],
            "/",
            s["holds_planned"],
            "p95",
            s["hold_ms"]["p95"],
            "false",
            s["injected_false_holds"],
            "/",
            s["noncommands"],
            "stale",
            s["stale_submitted"],
        )
    print(len(pending), "pending")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", default=Path("artifacts/verification/lab-sweep-s42"))
    p.add_argument("--partial", action="store_true")
    args = p.parse_args()
    analyze(args.folder, partial=args.partial)
