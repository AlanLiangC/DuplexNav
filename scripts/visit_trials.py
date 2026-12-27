"""Run a preregistered set of text-only monitor and visit trials in the G1+ lab."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from contracts.messages import Command, Intervention, RunSpec
from evaluation.runner import RUNS, create_run, validated
from memory.journal import load, save
from nav.revisit import NEAR_M
from scripts.lab_sweep import execute

CONFIG = Path("configs/visit-trials.json")


def plans(cfg):
    for group in ("targets", "distractors"):
        for i, target in enumerate(cfg[group]):
            n = target["number"]
            arms = ["probe"] if group == "distractors" else ["monitor", "visit"]
            for arm in arms[::-1] if i % 2 else arms:
                key = f"{arm}-{n}"
                opening = Command(
                    event_id=f"{key}-watch", kind="monitor", text="顺便留意一下" + target["subject"]
                )
                response = Intervention(
                    after_action=1,
                    when_reported=True,
                    offset_ms=cfg["delay_ms"],
                    command=Command(event_id=f"{key}-response", text=cfg["response"]),
                    expect="interrupt",
                )
                yield (
                    arm,
                    n,
                    RunSpec(
                        mode="duplex_lab",
                        episode_ids=[n],
                        seed=cfg["seed"],
                        policy_profile=cfg["profile"],
                        observer="hybrid",
                        arc_limit_m=cfg["arc_limit_m"],
                        opening=opening,
                        interventions=[] if arm == "monitor" else [response],
                    ),
                )


def freeze(folder, tag):
    cfg = load(CONFIG)
    if cfg["review"]["max_distance_m"] != NEAR_M:
        raise ValueError("trial range criterion and controller disagree")
    table, hashes = [], set()
    for arm, n, spec in plans(cfg):
        run_id = f"check-{arm}-{n}-{tag}"
        root = RUNS / "duplex_lab" / run_id
        if not root.exists():
            create_run(spec, run_id=run_id)
        meta, trial = validated(root)
        if trial.model_copy(update={"request_id": spec.request_id}) != spec:
            raise ValueError(f"unexpected spec at {root}")
        table.append(dict(arm=arm, number=n, run_id=run_id))
        hashes.add(meta["source_sha256"])
    if len(hashes) != 1:
        raise ValueError("all arms must use the same source")
    plan = dict(config=cfg, source_sha256=hashes.pop(), runs=table)
    if (folder / "plan.json").exists() and plan != load(folder / "plan.json"):
        raise ValueError("this tag was used for another condition")
    save(folder / "plan.json", plan)
    return table


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tag", default="s42")
    p.add_argument("--devices", default="0:8050,1:8050")
    p.add_argument("--plan-only", action="store_true")
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,24}", args.tag):
        p.error("invalid tag")
    folder = Path("artifacts/verification") / ("visit-trials-" + args.tag)
    folder.mkdir(parents=True, exist_ok=True)
    execute(freeze(folder, args.tag), folder, args)
