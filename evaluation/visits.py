"""Audit scripted text visits after the lab closes.

A second observation and a matching visual verdict are necessary conditions.
They are not ground truth about the requested object. Keep the SDK's original
task verdict and the two human reviews of the images separate.
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from evaluation.reports import csv_file, quantile, read_events
from evaluation.runner import RUNS, validated
from memory.journal import load, save
from scripts.visit_trials import plans


def step(identity):
    return int(identity.rsplit(":", 1)[-1])


def unique(events, kind):
    selected = [e for e in events if e["kind"] == kind]
    if len(selected) > 1:
        raise ValueError(f"unexpected multiple {kind} events")
    return selected[0] if selected else None


def wall(start, end):
    if not (start and end):
        return None
    return round((end["wall_monotonic_ns"] - start["wall_monotonic_ns"]) / 1e6, 2)


def analyze(events, state, directory, rule=None):
    if not events or events[-1]["kind"] != "episode.ended":
        raise ValueError("journal is open")
    origin = state["tasks"][0]["id"]
    reports = unique(events, "monitor.reported")
    switch = unique(events, "reference.resolved")
    resume = unique(events, "task.resumed")
    report = reports["payload"] if reports else {}
    resolution = switch["payload"] if switch else {}
    key = resolution.get("task_id")
    evidence = report.get("frames", [])
    checks = [e for e in events if e["kind"] == "vision.result" and e["payload"].get("tool") == "revisit"]
    claims = [e for e in events if e["kind"] == "stage.stop_candidate" and e["payload"]["task_id"] == key]
    success = [e for e in claims if e["payload"]["evidence"] == "reference_matched"]
    actions = [e for e in events if e["kind"] == "action.submitted"]
    local = [e for e in actions if e["payload"]["ticket"]["task_id"] == key]
    if (
        len(success) != len(claims)
        or len(claims) > 1
        or any(e["payload"]["action"] == "STOP" for e in local)
    ):
        raise ValueError("a local visit sent a terminal command or claimed unsupported success")
    if reports and (
        len(set(evidence)) < 2 or [step(x) for x in evidence] != sorted(set(map(step, evidence)))
    ):
        raise ValueError("report lacks distinct ordered frames")
    if switch and (
        not reports
        or resolution["report_id"] != report["report_id"]
        or resolution["evidence_ids"] != evidence
        or reports["seq"] >= switch["seq"]
    ):
        raise ValueError("report and switch differ")
    if any(x["payload"]["report_id"] != report.get("report_id") for x in checks):
        raise ValueError("visually checked a different report")
    verified = success[0]["payload"]["frame"] if success else None
    ranges = [e for e in events if e["kind"] == "reference.range" and not e["payload"]["stale"]]
    if rule and len(local) > rule["max_local_actions"]:
        raise ValueError("local search exceeded declared action budget")
    if verified:
        if not switch or not any(
            e["payload"].get("matched")
            and not e["payload"]["stale"]
            and e["payload"]["verdict"] == "yes"
            and e["payload"]["confidence"] >= 0.80
            and e["payload"]["evidence_frame_ids"] == [evidence[-1], verified]
            and step(verified) > step(evidence[-1])
            and switch["seq"] < e["seq"] < success[0]["seq"]
            for e in checks
        ):
            raise ValueError("no fresh two-view check at claimed completion")
        if rule and not any(
            e["payload"]["frame"] == verified
            and e["payload"]["report_id"] == report["report_id"]
            and e["payload"].get("near")
            and not e["payload"]["obstructed"]
            and e["payload"]["threshold_m"] == rule["max_distance_m"]
            and 0 < e["payload"]["distance_m"] <= rule["max_distance_m"]
            and switch["seq"] < e["seq"] < success[0]["seq"]
            for e in ranges
        ):
            raise ValueError("missing or inconsistent range support")
    for ident in [*evidence, *([verified] if verified else [])]:
        if not (directory / "frames" / f"{step(ident):08d}.jpg").is_file():
            raise ValueError("lost evidence frame")
    watch = next((m for m in state["monitors"].values() if m["id"] == report.get("report_id")), None)
    restore = bool(
        switch
        and resume
        and watch
        and watch["owner"] == origin == resume["payload"]["task_id"]
        and resume["payload"]["stage"] == watch["reported_stage"]
        and resume["payload"]["resume_anchor"] is not None
        and step(state["home_anchor"]) == 0
        and resume["seq"] > switch["seq"]
    )
    restored = next(
        (
            e
            for e in actions
            if restore and e["seq"] > resume["seq"] and e["payload"]["ticket"]["task_id"] == origin
        ),
        None,
    )
    if switch and any(not e["payload"].get("cause", "").startswith("reference_") for e in local):
        raise ValueError("unbounded visit action")
    return dict(
        reported=bool(reports),
        resolved=bool(switch),
        frames=",".join(str(step(x)) for x in evidence),
        review_steps=",".join(str(e["step_id"]) for e in checks),
        recognized=any(e["payload"].get("matched") and not e["payload"]["stale"] for e in checks),
        estimates_m=[round(e["payload"]["distance_m"], 3) for e in ranges if "distance_m" in e["payload"]],
        needs_range=bool(rule),
        confirmed=bool(verified),
        confirmed_step=step(verified) if verified else None,
        local_actions=len(local),
        reverses=sum(e["payload"]["cause"] == "reference_adjust" for e in local),
        turns=sum(e["payload"]["cause"] == "reference_turn" for e in local),
        stage_restored=restore,
        next_action=bool(restored),
        response_ms=wall(reports, switch),
        first_move_ms=wall(switch, local[0]) if local else None,
        until_resume_ms=wall(switch, resume),
        until_resume_sim_s=round(resume["sim_time_s"] - switch["sim_time_s"], 3) if restore else None,
    )


def trial(path, row, cfg, sha256, rule):
    meta, spec = validated(path)
    if meta["source_sha256"] != sha256 or spec.model_copy(update={"request_id": cfg.request_id}) != cfg:
        raise ValueError(f"unexpected configuration for {path.name}")
    ep = path / "episodes" / f"{row['number']:04d}"
    report = load(ep / "summary.json", {})
    status = report.get("status", "pending")
    trial = dict(**row, status=status, instruction=spec.opening.text)
    if status != "completed":
        return trial
    attempt = load(ep / "current.json")["attempt"]
    direct = ep / "attempts" / f"{attempt:04d}"
    if report != load(direct / "summary.json") or not report["replay_match"]:
        raise ValueError("inconsistent official result")
    journal = list(read_events(direct / "events.jsonl"))
    stats = load(path / "interaction.json")[f"{row['number']}/{attempt:04d}"]
    data = analyze(journal, load(direct / "state.json"), direct, rule)
    return dict(
        trial,
        **data,
        attempt=attempt,
        sdk_success=bool(report["success"]),
        sdk_earned=report["earned"],
        sdk_possible=report["possible"],
        sdk_reason=report["reason"],
        stale_candidates=stats["stale_candidates"],
        stale_submissions=stats["stale_submissions"],
        decisions=stats["decisions"],
        success_after_resume=bool(data["next_action"] and report["success"]),
        confirmed_and_success=bool(data["confirmed"] and data["next_action"] and report["success"]),
    )


def aggregate(rows):
    keys = (
        "reported",
        "resolved",
        "recognized",
        "confirmed",
        "local_actions",
        "stage_restored",
        "next_action",
        "stale_candidates",
        "stale_submissions",
        "sdk_success",
        "sdk_earned",
        "sdk_possible",
        "success_after_resume",
        "confirmed_and_success",
    )
    return dict(
        selected=len(rows),
        statuses=Counter(row["status"] for row in rows),
        **{k: sum(row.get(k, 0) for row in rows) for k in keys},
        resume_wall_ms_p50=quantile([x["until_resume_ms"] for x in rows if x.get("stage_restored")], 0.5),
    )


def report(folder, root):
    plan = load(folder / "plan.json")
    design = {(arm, n): cfg for arm, n, cfg in plans(plan["config"])}
    rows = []
    verify = set()
    for item in plan["runs"]:
        key = (item["arm"], item["number"])
        name = item["run_id"]
        if name in verify or Path(name).name != name or key not in design:
            raise ValueError("invalid or duplicate entry")
        verify.add(name)
        rows.append(
            trial(root / name, item, design.pop(key), plan["source_sha256"], plan["config"].get("review"))
        )
    if design or not rows:
        raise ValueError("incomplete preregistration")
    totals = {arm: aggregate([r for r in rows if r["arm"] == arm]) for arm in ("monitor", "visit", "probe")}
    save(folder / "results.json", dict(source_sha256=plan["source_sha256"], totals=totals, rows=rows))
    csv_file(folder / "trials.csv", rows, list(dict.fromkeys(k for r in rows for k in r)))
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--root", type=Path, default=RUNS / "duplex_lab")
    args = parser.parse_args()
    for arm, results in report(args.folder, args.root).items():
        print(arm, results)
