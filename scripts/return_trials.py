"""Create paired, scripted return trials from trusted local Home10 snapshots."""

import argparse
import re
from pathlib import Path

from contracts.messages import Mode, Profile, RunSpec
from evaluation.runner import RUNS, create_run, validated
from memory.journal import load, save
from scripts.lab_sweep import execute

CONFIG = Path("configs/return-trials.json")


def freeze(folder, tag, sources):
    cfg = load(CONFIG)
    table, hashes = [], {}
    for source in sources:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,36}", source):
            raise ValueError("invalid source ID")
        path = RUNS / "home10_eval" / source
        manifest, spec = validated(path)
        if spec.mode != Mode.EVAL or spec.policy_profile != Profile.SPATIAL:
            raise ValueError("select a local spatial benchmark")
        hashes[source] = manifest["source_sha256"]
        for n in cfg["episodes"]:
            trial = RunSpec(
                mode=Mode.LAB,
                episode_ids=[n],
                policy_profile=cfg["profile"],
                arc_limit_m=cfg["arc_limit_m"],
                seed=cfg["seed"],
                interventions=[cfg["condition"]],
            )
            run_id = f"home-{source}-{n}-{tag}"
            target = RUNS / "duplex_lab" / run_id
            if not target.exists():
                create_run(trial, run_id=run_id, frozen=dict(manifest, path=path))
            recorded, actual = validated(target)
            if (
                recorded["source_sha256"] != hashes[source]
                or actual.model_copy(update={"request_id": trial.request_id}) != trial
            ):
                raise ValueError(f"different experiment at {target}")
            table.append(dict(arm=source, number=n, run_id=run_id))
    # Interleave paired runs so they see similar levels of inference contention.
    table.sort(key=lambda item: item["number"])
    plan = dict(config=cfg, runs=table, sources=hashes)
    if (folder / "plan.json").exists() and plan != load(folder / "plan.json"):
        raise ValueError("tag already used with another condition")
    save(folder / "plan.json", plan)
    return table


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sources", nargs="+", help="trusted local home10_eval run IDs")
    p.add_argument("--tag", default="s42")
    p.add_argument("--devices", default="0:8050,1:8050")
    p.add_argument("--plan-only", action="store_true")
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    if not re.fullmatch("[a-zA-Z0-9_-]{1,24}", args.tag) or len(args.sources) != len(set(args.sources)):
        p.error("invalid tag or duplicate source")
    folder = Path("artifacts/verification") / ("return-trials-" + args.tag)
    folder.mkdir(parents=True, exist_ok=True)
    execute(freeze(folder, args.tag, args.sources), folder, args)
