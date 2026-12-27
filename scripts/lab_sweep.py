"""Matched, scripted interactive trials. Freeze all arms before starting any simulator."""

from __future__ import annotations

import argparse
import os
import queue
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from contracts.messages import Intervention, RunSpec
from evaluation.catalog import episode
from evaluation.runner import RUNS, create_run
from memory.journal import load, save

CONFIG = Path("configs/lab-sweep.json")


def variants(config):
    def make(key, kind, expected, text="", *, after=1, wait=0, held=False, stage=1, walk=0):
        return Intervention(
            after_action=after,
            after_walk=walk,
            when_held=held,
            min_stage=stage,
            offset_ms=wait,
            command=dict(event_id=key, kind=kind, text=text),
            expect=expected,
        )

    def pause(prefix, settings, *, start=1, stage=1, walk=0, reissue=None):
        common = dict(after=start, stage=stage, walk=walk)
        return [
            make(prefix + "-stop", "text", "hold", "等一下。", wait=settings["issue_ms"], **common),
            make(
                prefix + "-go",
                "replace" if reissue else "resume",
                "replace" if reissue else "resume",
                reissue or "",
                wait=settings["held_ms"],
                held=True,
                **common,
            ),
        ]

    arcs = config["interruption"]
    routing = config["routing"]
    for i, n in enumerate(config["panel"]):
        opts = arcs["arc_limits"]
        for arc in opts[i % len(opts) :] + opts[: i % len(opts)]:
            plan = [e for walk in arcs["after_walks"] for e in pause("walk" + str(walk), arcs, walk=walk)]
            yield f"arc{round(arc * 100):03}", n, arc, plan
        for naive in [False, True] if i % 2 == 0 else [True, False]:
            plan = []
            for k, (idx, speech, label) in enumerate(
                zip(routing["after_actions"], routing["utterances"], routing["truth"], strict=True)
            ):
                if naive:
                    plan.extend(pause("extra" + str(k), routing, start=idx))
                plan.append(
                    make("input" + str(k), "text", label, speech, after=idx, wait=routing["issue_ms"])
                )
            plan.extend(pause("positive", routing, start=routing["positive_after"]))
            yield "pauseall" if naive else "classify", n, 0.55, plan
    cfg = config["recovery"]
    for i, n in enumerate(cfg["numbers"]):
        for resend in [False, True] if i % 2 == 0 else [True, False]:
            text = episode(n)["instruction"] if resend else None
            yield (
                "resend" if resend else "remember",
                n,
                0.55,
                pause("stage", cfg, stage=cfg["min_stage"], reissue=text),
            )


def freeze(folder, tag):
    config = load(CONFIG)
    table = []
    hashes = set()
    for arm, n, arc, plan in variants(config):
        run_id = f"{config['label']}-{arm}-{n}-{tag}"
        spec = RunSpec(
            mode="duplex_lab",
            episode_ids=[n],
            seed=config["seed"],
            policy_profile=config["profile"],
            interventions=plan,
            arc_limit_m=arc,
        )
        path = RUNS / "duplex_lab" / run_id
        if not path.exists():
            create_run(spec, run_id=run_id)
        doc = load(path / "manifest.json")
        if RunSpec.model_validate(doc["spec"]).model_copy(update={"request_id": spec.request_id}) != spec:
            raise RuntimeError(f"run spec differs for {run_id}")
        hashes.add(doc["source_sha256"])
        table.append(dict(arm=arm, number=n, run_id=run_id))
    if len(hashes) != 1:
        raise RuntimeError("mix of source versions, choose a new tag")
    save(folder / "plan.json", dict(config=config, source_sha256=hashes.pop(), runs=table))
    return table


def run(args):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,28}", args.tag):
        raise ValueError("invalid trial tag")
    folder = Path("artifacts/verification") / f"lab-sweep-{args.tag}"
    folder.mkdir(parents=True, exist_ok=True)
    table = freeze(folder, args.tag)
    execute(table, folder, args)


def execute(table, folder, args):
    """Execute a frozen table of independent, single-episode lab trials."""
    work = queue.Queue()
    for item in table:
        path = RUNS / "duplex_lab" / item["run_id"]
        state = load(path / "status.json")["status"]
        if state == "queued" or args.resume and state in {"failed", "partial", "aborted"}:
            work.put(path)
    print(work.qsize(), "frozen runs queued", flush=True)
    if args.plan_only:
        return

    def worker(device):
        gpu, _, port = device.partition(":")
        env = os.environ.copy()
        if port:
            env["LIGHTNAV_URL"] = f"ws://127.0.0.1:{int(port)}"
        while True:
            try:
                path = work.get_nowait()
            except queue.Empty:
                return
            print(f"start {device} {path.name}", flush=True)
            with (folder / (path.name + ".log")).open("a") as out:
                code = subprocess.call(
                    [sys.executable, "-u", "-m", "evaluation.runner", "resume", str(path), "--gpus", gpu],
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    env=env,
                )
            state = load(path / "status.json")["status"]
            print(f"end {device} {path.name} {code} {state}", flush=True)

    devices = args.devices.split(",")
    with ThreadPoolExecutor(len(devices)) as pool:
        list(pool.map(worker, devices))
    unfinished = [
        item["run_id"]
        for item in table
        if load(RUNS / "duplex_lab" / item["run_id"] / "status.json")["status"] != "completed"
    ]
    if unfinished:
        raise SystemExit(f"{len(unfinished)} incomplete runs, inspect logs in {folder}: {unfinished}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--devices",
        default="0:8050,1:8050",
        help="simulator GPU and optional local navigation port per worker",
    )
    parser.add_argument("--tag", default="s42")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--resume", action="store_true", help="retry only trials without an SDK score")
    run(parser.parse_args())
