"""Measure the displacement of a lab return only after the SDK has closed.

There is no SDK rubric for an appended task. This file never changes an SDK
result or sends a pose to a controller. Include every selected trial in counts.
"""

import argparse
import math
from collections import Counter
from pathlib import Path

import numpy as np

from evaluation.compare import distribution
from evaluation.reports import csv_file, read_events
from evaluation.runner import RUNS
from memory.journal import load, save
from nav.supervisor import is_return


def measure(item, path, threshold):
    ep = path / "episodes" / f"{item['number']:04d}"
    record = load(ep / "summary.json", {})
    status = record.get("status", "pending")
    result = dict(
        item, status=status, at_home=False, accepted=False, return_started=False, confirmed_stop=False
    )
    if status != "completed":
        return result
    directory = ep / "attempts" / f"{load(ep / 'current.json')['attempt']:04d}"
    if record != load(directory / "summary.json"):
        raise ValueError("unpublished attempt")
    events = list(read_events(directory / "events.jsonl"))
    if not events or events[-1]["kind"] != "episode.ended":
        raise ValueError("cannot analyze without a closed journal")
    turns = [e for e in events if e["kind"] == "task.activated" and is_return(e["payload"]["text"])]
    requests = [e for e in events if e["kind"] == "command.accepted" and e["payload"]["intent"] == "append"]
    if len(turns) > 1 or len(requests) > 1:
        raise ValueError("unexpected multiple return requests")
    start = turns[0] if turns else None
    back = [e for e in events if start and e["seq"] >= start["seq"]]
    reasons = Counter(e["payload"]["cause"] for e in back if e["kind"] == "action.submitted")
    stop = next(
        (e for e in back if e["kind"] == "action.submitted" and e["payload"]["action"] == "STOP"), None
    )
    confirmed = bool(
        stop
        and stop["payload"]["cause"]
        in ("home_rgb_match", "home_visual_match", "visually_supported", "verified_stationary_intent")
    )
    trajectory = np.loadtxt(directory / "trajectory.csv", skiprows=1, delimiter=",", ndmin=2)
    if len(trajectory) == 0 or not np.all(np.isfinite(trajectory)):
        raise ValueError("missing or invalid trajectory")
    xy = trajectory[:, 2:4]
    displacement = np.linalg.norm(xy - xy[0], axis=1)
    heading = trajectory[-1, 5] - trajectory[0, 5]
    split = (
        int(np.clip(np.searchsorted(trajectory[:, 0], start["step_id"]), 0, len(xy) - 1)) if start else None
    )
    at_home = bool(start and requests and confirmed and displacement[-1] <= threshold)
    result.update(
        replay_match=record["replay_match"],
        accepted=bool(requests),
        return_started=bool(start),
        switch_step=start["step_id"] if start else None,
        max_displacement_m=round(float(displacement.max()), 4),
        switch_displacement_m=round(float(displacement[split]), 4) if start else None,
        final_m=round(float(displacement[-1]), 4),
        final_heading_error_deg=round(
            math.degrees(abs(math.atan2(math.sin(heading), math.cos(heading)))), 2
        ),
        return_length_m=round(float(np.linalg.norm(np.diff(xy[split:], axis=0), axis=1).sum()), 4)
        if start
        else None,
        return_actions=sum(reasons.values()),
        reverse_steps=reasons["home_visual_step"],
        matches=sum(e["kind"] == "navigation.return" and bool(e["payload"].get("inliers")) for e in back),
        stop_cause=stop["payload"]["cause"] if stop else None,
        sdk_reason=record.get("reason"),
        confirmed_stop=confirmed,
        at_home=at_home,
        stale_submitted=sum(
            e["payload"]["ticket"][key] != e[key]
            for e in events
            if e["kind"] == "action.submitted"
            for key in ("episode_epoch", "goal_version", "session_id", "source_observation_id")
        ),
    )
    return result


def analyze(folder, root=RUNS / "duplex_lab", partial=False):
    plan = load(folder / "plan.json")
    cfg = plan["config"]
    rows = []
    for item in plan["runs"]:
        path = root / item["run_id"]
        manifest = load(path / "manifest.json")
        if manifest["spec"]["mode"] != "duplex_lab" or manifest["spec"]["episode_ids"] != [item["number"]]:
            raise ValueError(f"trial differs: {path.name}")
        if manifest["source_sha256"] != plan["sources"][item["arm"]]:
            raise ValueError("source digest differs from plan")
        row = measure(item, path, cfg["threshold_m"])
        if row["status"] != "completed" and not partial:
            raise ValueError(f"incomplete return experiment {path.name}")
        rows.append(row)
    data = {}
    for arm in plan["sources"]:
        subset = [r for r in rows if r["arm"] == arm]
        if sorted(r["number"] for r in subset) != sorted(cfg["episodes"]):
            raise ValueError(f"duplicate or missing trials in {arm}")
        data[arm] = dict(
            selected=len(subset),
            statuses=Counter(r["status"] for r in subset),
            accepted=sum(r["accepted"] for r in subset),
            started=sum(r["return_started"] for r in subset),
            confirmed_stop=sum(r["confirmed_stop"] for r in subset),
            at_home=sum(r["at_home"] for r in subset),
            stale_submitted=sum(r.get("stale_submitted", 0) for r in subset),
            final_m=distribution([r.get("final_m") for r in subset]),
            after_return_started_m=distribution([r["final_m"] for r in subset if r["return_started"]]),
        )
        print(arm, {k: v for k, v in data[arm].items() if k not in ("final_m", "after_return_started_m")})
    save(folder / "results.json", dict(config=cfg, arms=data, rows=rows))
    csv_file(folder / "trials.csv", rows, list(dict.fromkeys(k for row in rows for k in row)))
    return data


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", default=Path("artifacts/verification/return-trials-s42"))
    p.add_argument("--partial", action="store_true")
    args = p.parse_args()
    analyze(args.folder, partial=args.partial)
