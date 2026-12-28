"""Run, resume and audit ABotN-Bench using DuplexNav PointNav and official scoring."""

from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict
from datetime import UTC, datetime
from itertools import groupby
from uuid import uuid4

import numpy as np

from adapters.abotn.catalog import SPLITS, UPSTREAM, Task, select, use_sdk
from adapters.abotn.driver import evaluator_for_scene, metrics, run_task
from adapters.abotn.policy import REPLAY_FPS
from adapters.abotn.renderer import render_process
from evaluation import runner
from evaluation.reports import csv_file
from memory.journal import load, save
from nav.lightnav import point_prompt


def sdk_hash():
    h = hashlib.sha256()
    for file in [
        *sorted((UPSTREAM / "abotn_evaluator").rglob("*.py")),
        UPSTREAM / "render_server/render_sim_dynamic.py",
    ]:
        h.update(str(file.relative_to(UPSTREAM)).encode())
        h.update(file.read_bytes())
    return h.hexdigest()


def run_path(name):
    if not re.fullmatch("[A-Za-z0-9_-]{1,80}", name):
        raise ValueError("invalid run ID")
    root = runner.RUNS / "abotn" / name
    if root.is_symlink():
        raise ValueError("unexpected symlink")
    return root


def create(root, tasks, arc):
    cfg = dict(
        mode="abotn",
        policy_profile="duplex_pointnav",
        episode_ids=[t.number for t in tasks],
        arc_limit_m=arc,
        max_steps=100,
        replay_fps=REPLAY_FPS,
    )
    selection = [dict(**asdict(task), number=task.number) for task in tasks]
    manifest = dict(
        run_id=root.name,
        release="ABotN-Bench",
        created=runner.now(),
        spec=cfg,
        source_sha256=runner.source_hash(),
        sdk_sha256=sdk_hash(),
        selection=selection,
        config_sha256=runner.config_hash(dict(spec=cfg, selection=selection)),
    )
    root.mkdir(exist_ok=False, parents=True)
    dest = root / "source"
    for src in runner.source_files(runner.ROOT):
        target = dest / src.relative_to(runner.ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    if runner.source_hash(dest) != manifest["source_sha256"]:
        raise RuntimeError("source changed during snapshot")
    save(root / "manifest.json", manifest)
    save(root / "status.json", dict(status="queued", updated=runner.now(), selected=len(tasks), scored=0))


def restore(root):
    manifest = load(root / "manifest.json")
    cfg, selected = manifest["spec"], manifest["selection"]
    if (
        manifest["run_id"] != root.name
        or cfg["mode"] != "abotn"
        or runner.config_hash(dict(spec=cfg, selection=selected)) != manifest["config_sha256"]
        or sdk_hash() != manifest["sdk_sha256"]
        or runner.source_hash(root / "source") != manifest["source_sha256"]
    ):
        raise ValueError("ABotN manifest, frozen source or SDK mismatch")
    tasks = [Task(**{k: v for k, v in row.items() if k != "number"}) for row in selected]
    if [t.number for t in tasks] != cfg["episode_ids"] or len({t.directory for t in tasks}) != len(tasks):
        raise ValueError("missing or duplicate ABotN tasks")
    return manifest, tasks


def verify_motion(poses, decisions, distance):
    """Reproject the logged PointNav targets and executed local waypoints after scoring."""
    goal = None
    for before, after, step in zip(poses[:-1], poses[1:], decisions, strict=True):
        x, y = float(before["x"]), float(before["y"])
        # Initial poses can have nonzero pitch and roll. Use the SDK's actual planar block,
        # which need not be an orthogonal 2-D rotation.
        rot = np.array([float(before[k]) for k in ("r00", "r01", "r10", "r11")]).reshape(2, 2)
        forward, left = step["target_position"]
        if goal is None:
            goal = np.linalg.solve(rot.T, [forward, left]) + [x, y]
        expected = rot.T @ (goal - [x, y])
        if not np.allclose(expected, [forward, left], atol=1e-4, rtol=0) or step["prompt"] != point_prompt(
            forward, left
        ):
            raise ValueError("inconsistent robot-relative target")
        dx, dy = float(after["x"]) - x, float(after["y"]) - y
        if not any(math.dist(rot @ [fwd, -right], (dx, dy)) < 1e-4 for right, fwd in step["waypoint"]):
            raise ValueError("executed displacement does not match submitted waypoints")
    end = (float(poses[-1]["x"]), float(poses[-1]["y"]))
    if goal is None or not math.isclose(math.dist(goal, end), distance, abs_tol=1e-4):
        raise ValueError("final distance mismatch")


def audit_task(root, task):
    import av

    path = root / task.directory
    row = load(path / "summary.json")
    raw = load(path / "result.json")
    if not row or not raw or any(row.get(k) != v for k, v in metrics(task, raw).items()):
        raise ValueError(f"unverified result for {task.number}")
    steps = row["steps"]
    with (path / "trajectory.csv").open(encoding="utf-8-sig") as handle:
        poses = list(csv.DictReader(handle))
    decisions = [json.loads(x) for x in (path / "decisions.jsonl").read_text().splitlines()]
    events = [json.loads(x) for x in (path / "events.jsonl").read_text().splitlines()]
    counts = Counter(x["kind"] for x in events)
    with av.open(str(path / "playback.mp4")) as media:
        frames = sum(1 for _ in media.decode(video=0))
        fps = media.streams.video[0].average_rate
    if not (
        frames == steps + 1 == row["frames"]
        and fps == REPLAY_FPS
        and [int(p["step"]) for p in poses] == list(range(frames))
        and [d["frame_step"] for d in decisions] == list(range(steps))
        and counts["nav.prediction"]
        == counts["action.submitted"]
        == counts["observation.decision"]
        == steps
        and counts["observation.terminal"] == 1
        and not counts["command.received"]
        and events[-1]["kind"] == "episode.ended"
        and not events[-1]["payload"]["unconfirmed_action"]
        and all(e["run_id"] == root.name and e["seq"] == i for i, e in enumerate(events, 1))
    ):
        raise ValueError(f"inconsistent playback or decision log for {task.number}")
    verify_motion(poses, decisions, row["distance_m"])
    return row


def report(root, tasks):
    from abotn_evaluator.poi_goal.metrics import analyze_and_report as analyze_poi
    from abotn_evaluator.point_goal.metrics import analyze_and_report as analyze_point

    rows = [audit_task(root, t) for t in tasks]
    summaries = {}
    for split in SPLITS:
        batch = [r for r in rows if r["split"] == split]
        if not batch:
            continue
        base = root / split
        paths = {base / r["scene"] / r["task"] / "result.json" for r in batch}
        if paths != set(base.rglob("result.json")):
            raise ValueError(f"unexpected task in {split}")
        opts = dict(result_dir=str(base), output_path=str(base / "eval_summary.json"), per_scene=True)
        if split == "poi":
            summary = analyze_poi(**opts, mode="outdoor", arrive_threshold=2.0, per_poi=False)
            sr, spl = "success_rate", "spl"
        else:
            summary = analyze_point(**opts, mode=split)
            sr, spl = "sr_new", "spl_new"
        official = summary["overall"]
        success = sum(x["success"] for x in batch)
        if (
            official["count"] != len(batch)
            or not math.isclose(official[sr], success / len(batch))
            or not math.isclose(official[spl], sum(x["spl"] for x in batch) / len(batch))
        ):
            raise ValueError(f"official {split} metrics disagree with task records")
        summaries[split] = dict(
            scored=len(batch),
            successful=success,
            sr=official[sr],
            spl=official[spl],
            collisions=sum(x["collisions"] for x in batch),
            steps=sum(x["steps"] for x in batch),
        )
    result = dict(selected=len(tasks), scored=len(rows), splits=summaries)
    csv_file(root / "results.csv", rows, list(rows[0]))
    save(root / "analysis.json", result)
    return result


def execute(root, gpu, *, audit_only=False):
    with (root / ".lock").open("a") as lock, (root / "evaluation.log").open("a") as log:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        manifest, tasks = restore(root)
        if audit_only:
            with redirect_stdout(log), redirect_stderr(log):
                return report(root, tasks)
        if runner.source_hash() != manifest["source_sha256"]:
            raise ValueError("source changed, start a new ABotN run")
        done = 0

        def status(state, **other):
            save(
                root / "status.json",
                dict(
                    status=state, updated=runner.now(), gpu=gpu, scored=done, selected=len(tasks), **other
                ),
            )

        status("running")
        try:
            pending = []
            for epoch, task in enumerate(tasks, 1):
                if (root / task.directory).exists():
                    audit_task(root, task)
                    done += 1
                else:
                    task.check_resources()
                    pending.append((epoch, task))
            if pending:
                with render_process(gpu, root / "renderer.log") as pipe:
                    for _, group in groupby(pending, lambda pair: (pair[1].split, pair[1].scene)):
                        jobs = list(group)
                        ev, originals = evaluator_for_scene(jobs[0][1], root)
                        for epoch, task in jobs:
                            path = task.base / "annotations" / task.scene / (task.task + ".json")
                            if hashlib.sha256(path.read_bytes()).hexdigest() != task.sha256:
                                raise ValueError(f"changed task {task.number}")
                            status("running", current=task.number)
                            with redirect_stdout(log), redirect_stderr(log):
                                row = run_task(
                                    root,
                                    task,
                                    ev,
                                    originals[task.task],
                                    pipe,
                                    epoch,
                                    manifest["spec"]["arc_limit_m"],
                                )
                            done += 1
                            print(
                                f"[{done}/{len(tasks)}] {task.number} {row['reason']} SR={row['success']} "
                                f"SPL={row['spl']:.3f} steps={row['steps']}",
                                flush=True,
                            )
            with redirect_stdout(log), redirect_stderr(log):
                result = report(root, tasks)
            status("completed")
            return result
        except BaseException as exc:
            status("aborted" if isinstance(exc, KeyboardInterrupt) else "failed", reason=str(exc)[:300])
            raise


def main(argv=None):
    p = argparse.ArgumentParser(prog="bench.sh abotn", description=__doc__)
    p.add_argument("action", choices=["run", "list", "resume", "report"], default="run", nargs="?")
    p.add_argument("--split", choices=["all", *SPLITS], default="all")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--episodes", help="1-based indices in each selected split, e.g. 1,3-5 (default 1)")
    group.add_argument("--all", action="store_true", help="all episodes in selected splits")
    p.add_argument("--gpu", type=int, default=int(os.getenv("ABOTN_GPU", "0")))
    p.add_argument("--arc", type=float, default=0.55)
    p.add_argument("--name", help="run ID under $DUPLEX_RUNS/abotn")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if args.gpu < 0 or not 0.001 <= args.arc <= 1:
        p.error("invalid render GPU or arc limit")
    if args.action in {"report", "resume"} and (
        not args.name or args.dry_run or args.episodes or args.all or args.split != "all"
    ):
        p.error("resume/report require --name with no task overrides")
    if args.action in {"run", "list"}:
        if args.episodes and (
            not re.fullmatch(r"\d{1,4}(-\d{1,4})?(,\d{1,4}(-\d{1,4})?)*", args.episodes)
            or any(not runner.parse_numbers(part) for part in args.episodes.split(","))
        ):
            p.error("invalid episode range")
        numbers = (
            None
            if args.all or (args.action == "list" and not args.episodes)
            else runner.parse_numbers(args.episodes or "1")
        )
        tasks = select(args.split, numbers)
        print("selection", dict(Counter(t.split for t in tasks)), flush=True)
        for t in tasks:
            if args.action == "list":
                print(t.number, t.scene, t.task, t.poi)
            else:
                t.check_resources()
        if args.action == "list" or args.dry_run:
            return 0
    use_sdk()
    root = run_path(args.name or datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    if args.action == "run":
        create(root, tasks, args.arc)
    print(root, flush=True)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    result = execute(root, args.gpu, audit_only=args.action == "report")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
