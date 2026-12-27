"""Measure the local error of candidate return fixes on frozen RGB logs.

No closed-loop claims. Each fix receives the logged pose independently,
so a bad fix cannot change which images the controller saw next.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import cv2
import numpy as np

from evaluation.compare import distribution
from evaluation.odometry import CachedDepth
from evaluation.reports import csv_file, read_events
from memory.journal import load, save
from nav.geometry import Pose
from nav.lightnav import Frame
from nav.relocalization import localize
from nav.trail import View


def candidates(directory, depth):
    """Use only camera frames, estimates and the transition observed on the way back."""
    events = list(read_events(directory / "events.jsonl"))
    returning = [e for e in events if e["kind"] == "navigation.return"]
    if not returning:
        return []
    start = returning[0]["step_id"]
    pitch = {e["step_id"]: e["payload"]["pitch_deg"] for e in events if e["kind"] == "observation.decision"}
    steps = []
    refs = {}
    last_departure = last_arrival = previous = None
    for e in events:
        if e["kind"] != "geometry.estimate":
            continue
        k, d = e["step_id"], e["payload"]
        jpeg = directory / "frames" / f"{k:08d}.jpg"
        rgb = Frame(e["source_observation_id"], k, e["sim_time_s"], jpeg.read_bytes(), pitch[k])
        camera = depth.estimate(rgb)
        item = View(Pose(*d["local_pose"]), camera, k)
        if k <= start:
            if previous:
                prior, step = Pose(*d["prior"]), Pose(*d["delta"])
                if prior.length >= 0.1 and step.length >= 0.09:
                    offset = last_departure.pose.to(previous.pose)
                    if offset.length >= 0.12 or abs(offset.yaw) > 0.85:
                        last_departure = previous
                        refs[previous.step] = previous
            else:
                last_departure = item
            if not last_arrival or last_arrival.pose.to(item.pose).length >= 0.28:
                last_arrival = item
                refs[k] = item
            previous = item
        else:
            fix = localize(list(refs.values()), item.image, item.pose)
            steps.append((k, item.pose, fix))
    return steps


def score(directory, samples):
    if not samples:
        return []
    # Stage two has exclusive access to the completed SDK recording.
    data = np.loadtxt(directory / "trajectory.csv", delimiter=",", skiprows=1, ndmin=2)
    poses = {int(t[0]): Pose(t[2], t[3], t[5]) for t in data}
    results = []
    for k, prior, fix in samples:
        row = dict(step=k, found=bool(fix))
        if fix:
            ref = poses[max(min(poses), fix.step)]
            actual = ref.to(poses[k])
            row.update(reference=fix.step, votes=fix.votes, inliers=fix.inliers)
            for name, pose in (("logged", prior), ("consensus", fix.pose)):
                error = actual.to(fix.camera.to(pose))
                row[name + "_m"] = round(error.length, 5)
                row[name + "_deg"] = round(abs(math.degrees(error.yaw)), 4)
        results.append(row)
    return results


def evaluate(roots, out, cache):
    cv2.setNumThreads(1)
    engine = CachedDepth(cache)
    rows = []
    runs = {}
    try:
        for root in roots:
            m = load(root / "manifest.json")
            if (
                m["spec"]["policy_profile"] != "duplex_spatial"
                or load(root / "status.json")["status"] != "completed"
                or root.name in runs
            ):
                raise ValueError("requires separate completed spatial runs")
            runs[root.name] = m["source_sha256"]
            for n in m["spec"]["episode_ids"]:
                ep = root / "episodes" / f"{n:04d}"
                attempt = load(ep / "current.json")["attempt"]
                directory = ep / "attempts" / f"{attempt:04d}"
                samples = candidates(directory, engine)
                scores = score(directory, samples)
                if scores:
                    print(root.name, n, len(scores), sum(x["found"] for x in scores), flush=True)
                    rows.extend(dict(run=root.name, number=n, **x) for x in scores)
    finally:
        engine.close()
    if not rows:
        raise ValueError("no return samples")
    valid = [x for x in rows if x["found"]]
    summary = dict(
        metric="One-step error relative to the selected outbound reference. Not final return error.",
        runs=runs,
        attempts=len(rows),
        fixes=len(valid),
        shorter=sum(x["consensus_m"] < x["logged_m"] for x in valid),
        further=sum(x["consensus_m"] > x["logged_m"] for x in valid),
        **{
            k: distribution([r[k] for r in valid])
            for k in ("logged_m", "consensus_m", "logged_deg", "consensus_deg")
        },
    )
    out.mkdir(parents=True, exist_ok=True)
    save(out / "report.json", summary)
    csv_file(out / "frames.csv", rows, list(dict.fromkeys(k for r in rows for k in r)))
    print({k: v for k, v in summary.items() if k not in ("runs", "metric")})
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("roots", type=Path, nargs="+")
    p.add_argument("--cache", type=Path)
    p.add_argument("--out", type=Path, default=Path("artifacts/verification/relocalization"))
    args = p.parse_args()
    evaluate(args.roots, args.out, args.cache)
