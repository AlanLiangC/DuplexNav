"""Post-run validation of motion estimates, never imported by the policy.

First compute all estimates from the recorded RGB and commands. Only then
load the SDK trajectory to score drift. No results are served to a policy.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import time
from pathlib import Path

import cv2
import numpy as np

from evaluation.reports import csv_file, quantile, read_events
from memory.journal import atomic, load, save
from nav.camera import PROTOCOL, decode, rectify
from nav.geometry import DepthClient, Ground, Pose, integrate, motion_prior
from nav.lightnav import Frame
from nav.xvi_action import wrap


class CachedDepth:
    """Post-run only. Use a separate cache directory per model/configuration."""

    def __init__(self, folder: Path | None):
        self.client = DepthClient()
        self.folder = folder
        if folder:
            folder.mkdir(parents=True, exist_ok=True)

    def close(self):
        self.client.close()

    def estimate(self, frame):
        if not self.folder:
            return self.client.estimate(frame)
        start = time.monotonic()
        key = hashlib.sha256(PROTOCOL.encode() + frame.jpeg).hexdigest()
        path = self.folder / (key + ".bin")
        if not path.exists():
            g = self.client.estimate(frame)
            data = (
                np.rint(g.depth * 1000 / g.scale).astype("<u2").tobytes()
                + np.rint(g.normal * 127).astype(np.int8).tobytes()
            )
            atomic(path, data)
        d, n = decode(path.read_bytes())
        image = cv2.cvtColor(rectify(frame.jpeg), cv2.COLOR_BGR2GRAY)
        return Ground(
            frame.observation_id,
            image,
            d,
            n,
            float(frame.pitch_deg or 0),
            1000 * (time.monotonic() - start),
        )


def infer(directory, engine, *, flow=False, refine=False):
    from nav.registration import refine as register

    events = list(read_events(directory / "events.jsonl"))
    pitch = {e["step_id"]: e["payload"]["pitch_deg"] for e in events if e["kind"] == "observation.decision"}
    steps = []
    prior_pose = fused_pose = Pose()
    last, action = None, None
    keys = []
    for e in events:
        if flow and e["kind"] == "observation.keyframe":
            step = e["step_id"]
            image = directory / "frames" / f"{step:08d}.jpg"
            if image.exists():
                keys.append(Frame(e["source_observation_id"], step, e["sim_time_s"], image.read_bytes()))
        if e["kind"] != "action.submitted":
            continue
        step = e["step_id"]
        image = directory / "frames" / f"{step:08d}.jpg"
        frame = Frame(e["source_observation_id"], step, e["sim_time_s"], image.read_bytes(), pitch[step])
        rgb = engine.estimate(frame)
        if last:
            estimate = (
                register(last, rgb, action, keys, engine)
                if refine
                else integrate(last, rgb, action, keys if flow else None)
            )
            prior = motion_prior(action)
            prior_pose = prior_pose.then(prior)
            fused_pose = fused_pose.then(estimate.delta)
            steps.append((step, prior_pose, fused_pose, prior, estimate, rgb.latency_ms, rgb.has_floor))
        last, action = rgb, e["payload"]["action"]
        keys.clear()
    return steps


def audit(directory, steps):
    log = np.loadtxt(directory / "trajectory.csv", delimiter=",", skiprows=1)
    poses = {int(t[0]): Pose(t[2], t[3], t[5]) for t in log}
    initial = previous = poses[min(poses)]
    for step, prior_pose, fused_pose, prior, estimate, ms, floor in steps:
        current = poses[step]
        delta = previous.to(current)
        loc = initial.to(current)
        previous = current
        errors = {}
        for key, global_pose, relative in (
            ("prior", prior_pose, prior),
            ("rgb", fused_pose, estimate.delta),
        ):
            errors.update(
                {
                    key + "_step_m": delta.to(relative).length,
                    key + "_step_deg": abs(math.degrees(wrap(delta.yaw - relative.yaw))),
                    key + "_drift_m": loc.to(global_pose).length,
                    key + "_drift_deg": abs(math.degrees(wrap(loc.yaw - global_pose.yaw))),
                    key + "_yaw": math.degrees(relative.yaw),
                    key + "_move": relative.length,
                }
            )
        yield dict(
            number=int(directory.parents[1].name),
            step=step,
            motion="walk" if prior.length > 0.01 else "turn/head",
            method=estimate.method,
            inliers=estimate.inliers,
            matches=estimate.matches,
            error_px=estimate.error_px,
            ms=ms,
            has_floor=floor,
            sdk_relative_m=delta.length,
            sdk_relative_deg=math.degrees(delta.yaw),
            **errors,
        )


def summarize(rows):
    fields = (
        "prior_step_m",
        "rgb_step_m",
        "prior_step_deg",
        "rgb_step_deg",
        "prior_drift_m",
        "rgb_drift_m",
        "prior_drift_deg",
        "rgb_drift_deg",
        "ms",
    )
    return dict(
        count=len(rows),
        registered=sum(r["method"] != "prior" for r in rows),
        floor_seen=sum(bool(r["has_floor"]) for r in rows),
        **{
            key: dict(
                median=quantile([r[key] for r in rows], 0.5),
                p95=quantile([r[key] for r in rows]),
                mean=float(np.mean([r[key] for r in rows])) if rows else None,
            )
            for key in fields
        },
    )


def main(args):
    cv2.setNumThreads(1)
    root = args.root
    if load(root / "status.json")["status"] != "completed":
        raise ValueError("only a finished archived run is eligible")
    files = sorted(
        p / "attempts" / f"{load(p / 'current.json')['attempt']:04d}"
        for p in (root / "episodes").iterdir()
        if p.is_dir()
    )
    client = CachedDepth(args.cache)
    try:
        estimated = {
            directory: infer(directory, client, flow=args.flow or args.refine, refine=args.refine)
            for directory in files
        }
    finally:
        client.close()
    rows = [r for directory, steps in estimated.items() for r in audit(directory, steps)]
    args.out.mkdir(parents=True, exist_ok=True)
    report = {key: summarize([r for r in rows if r["motion"] == key]) for key in ("walk", "turn/head")}
    report["overall"] = summarize(rows)
    save(
        args.out / "report.json",
        dict(
            diagnostic="post-run only",
            run=root.name,
            flow=args.flow or args.refine,
            refine=args.refine,
            cached=args.cache is not None,
            summary=report,
        ),
    )
    csv_file(args.out / "frames.csv", rows, list(rows[0]))
    for key, stats in report.items():
        print(
            key,
            stats["registered"],
            "/",
            stats["count"],
            {k: v["p95"] for k, v in stats.items() if isinstance(v, dict)},
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--flow", action="store_true")
    p.add_argument(
        "--refine", action="store_true", help="check uncertain registration with intermediate views"
    )
    p.add_argument("--cache", type=Path, help="post-run RGB depth cache, timing invalid when enabled")
    p.add_argument("--root", type=Path, default=Path("artifacts/runs/home10_eval/pilot-v3"))
    p.add_argument("--out", type=Path, default=Path("artifacts/verification/odometry"))
    main(p.parse_args())
