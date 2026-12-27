"""Compare whole-instruction, staged and evidence-verified stopping on Home10.

The panel is fixed before launching the three independent simulator batches.
Nothing in the policy can read these selections or the post-run diagnostics.
"""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path

from brain.intents import plan_stages
from contracts.messages import RunSpec
from evaluation.catalog import catalog
from evaluation.compare import analyze
from evaluation.reports import csv_file, read_events
from evaluation.runner import RUNS, create_run, validated
from memory.journal import load, save

CONFIG = Path("configs/stopping.json")
RULES = ("direct", "staged", "verified")


def choose(config, data):
    if data["release"] != config["release"] or tuple(config["rules"]) != RULES:
        raise ValueError("unexpected release or stopping rules")
    ids = [r["number"] for r in data["episodes"] if r["family"] in config["families"]]
    counts = Counter(r["family"] for r in data["episodes"] if r["family"] in config["families"])
    if counts != config["families"] or len(ids) != len(set(ids)):
        raise ValueError("incomplete family or duplicate episode")
    return sorted(ids)


def setup(tag, folder, create=False):
    config = load(CONFIG)
    ids = choose(config, catalog())
    paths = [RUNS / "home10_eval" / f"stop-{rule}-{tag}" for rule in RULES]
    if create and (any(p.exists() for p in paths) or (folder / "plan.json").exists()):
        raise ValueError("Use a new tag or resume the existing runs explicitly")
    rows = {}
    for rule, path in zip(RULES, paths, strict=True):
        expected = RunSpec(
            mode="home10_eval",
            episode_ids=ids,
            policy_profile=config["profile"],
            seed=config["seed"],
            observer=config["observer"],
            arc_limit_m=config["arc_limit_m"],
            stop_rule=rule,
        )
        if create:
            create_run(expected, run_id=path.name)
        meta, spec = validated(path)
        if (
            meta["run_id"] != path.name
            or meta["release"] != config["release"]
            or spec.model_copy(update={"request_id": expected.request_id}) != expected
        ):
            raise ValueError(f"wrong configuration in {path.name}")
        rows[rule] = dict(run_id=path.name, config=meta["config_sha256"], source=meta["source_sha256"])
    if len({r["source"] for r in rows.values()}) != 1:
        raise ValueError("the three runs must use one frozen source")
    plan = dict(config=config, ids=ids, runs=rows)
    if create:
        folder.mkdir(exist_ok=True, parents=True)
        save(folder / "plan.json", plan)
    elif plan != load(folder / "plan.json"):
        raise ValueError("recorded experiment differs from requested experiment")
    return paths


def inspect_trial(trial, rule, instruction, summary):
    """Count only decoded stops and actual SDK terminal actions, never blank paths."""
    ready = terminal = stops = reviews = checks = deferred = predictions = stages = 0
    pointing_only = 0
    for e in read_events(trial / "events.jsonl"):
        kind, p = e["kind"], e["payload"]
        if kind == "policy.ready":
            if p.get("stop_rule") != rule:
                raise ValueError("wrong policy")
            ready += 1
        elif kind == "nav.connected" and rule == "direct" and p["instruction"] != instruction:
            raise ValueError("direct method must see the whole instruction")
        elif kind == "nav.prediction":
            predictions += 1
            stops += int(p["stop"])
            pointing_only += int(not p["stop"] and (p.get("pointing") or {}).get("apos_state") == "stop")
        elif kind == "vision.result" and p["tool"] == "stop":
            reviews += 1
        elif kind == "stage.stop_candidate":
            stages += 1
        elif kind == "stage.stop_deferred":
            deferred += 1
        elif kind == "vision.result" and p["tool"] in ("floor", "approach"):
            checks += 1
        elif kind == "action.submitted" and p["action"] == "STOP":
            terminal += 1
        elif kind == "command.received":
            raise ValueError("user input during benchmark")
    if (
        ready != 1
        or terminal > 1
        or (rule != "verified" and (reviews or deferred or checks or stages > stops))
        or (rule == "direct" and (stages > 1 or stops > 1))
    ):
        raise ValueError(f"invalid stop gate events in {trial}")
    scored = summary.get("success") is not None and summary.get("status") == "completed"
    return dict(
        text_stages=len(plan_stages(instruction, explicit_visits=False)),
        predictions=predictions,
        decoded=stops,
        pointing_only=pointing_only,
        any_pointing_only=int(pointing_only > 0),
        verified_calls=reviews,
        approach_checks=checks,
        deferred=deferred,
        stage_stops=stages,
        sdk_stops=terminal,
        stopped_failed=int(scored and terminal == 1 and not summary["success"]),
        stalls=int(summary.get("reason") == "stall_timeout"),
        score_if_stopped=summary.get("earned") if terminal else None,
    )


def report(paths, folder):
    if not all(load(p / "status.json")["status"] == "completed" for p in paths):
        raise ValueError("an arm has not completed. Inspect status.json before generating final results")
    paired = analyze(paths, folder)
    details, totals = [], {}
    for rule, root in zip(RULES, paths, strict=True):
        info = paired["runs"][root.name]
        if (
            info["stop_rule"] != rule
            or info["errors"].get("stale_action")
            or info["errors"].get("missing_ticket")
        ):
            raise ValueError("stopping arm or ticket audit failed")
        for selection in load(root / "manifest.json")["selection"]:
            n = selection["number"]
            path = root / "episodes" / f"{n:04d}"
            trial = path / "attempts" / f"{load(path / 'current.json')['attempt']:04d}"
            s = load(trial / "summary.json")
            details.append(
                dict(
                    rule=rule,
                    number=n,
                    family=selection["family"],
                    scene=selection["scene"],
                    success=s.get("success"),
                    earned=s.get("earned"),
                    possible=s.get("possible"),
                    reason=s.get("reason"),
                    **inspect_trial(trial, rule, selection["instruction"], s),
                )
            )
        arm = [row for row in details if row["rule"] == rule]
        totals[rule] = {}
        for label in ["all", *sorted({row["family"] for row in arm})]:
            sample = [row for row in arm if label == "all" or label == row["family"]]
            totals[rule][label] = dict(
                n=len(sample),
                parsed_multi=sum(r["text_stages"] > 1 for r in sample),
                **{
                    k: sum(row[k] for row in sample)
                    for k in (
                        "predictions",
                        "decoded",
                        "pointing_only",
                        "any_pointing_only",
                        "verified_calls",
                        "approach_checks",
                        "deferred",
                        "stage_stops",
                        "sdk_stops",
                        "stopped_failed",
                        "stalls",
                    )
                },
            )
        print(rule, totals[rule]["all"])
    save(folder / "stops.json", totals)
    csv_file(folder / "stops.csv", details, list(details[0]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["prepare", "report"])
    p.add_argument("--tag", default="s42")
    a = p.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,26}", a.tag):
        p.error("invalid local label")
    directory = Path("artifacts/verification") / ("stopping-" + a.tag)
    roots = setup(a.tag, directory, a.action == "prepare")
    if a.action == "report":
        report(roots, directory)
    else:
        print("Prepared", *[r.name for r in roots])
