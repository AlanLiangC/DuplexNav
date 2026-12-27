"""Re-export an already scored recording after a terminal IPC race.

An interrupted export is distinct from an unscored attempt. Never retry a
scored failure or change what the official scorer returned.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from local400.evidence import export

from evaluation.catalog import catalog, dataset, episode
from evaluation.reports import read_events, summarize
from evaluation.runner import now, publish
from memory.journal import load, save


def recover(root: Path):
    manifest = load(root / "manifest.json")
    if manifest["dataset"] != catalog()["fingerprint"] or manifest["spec"]["mode"] != "home10_eval":
        raise ValueError("only a matching benchmark recording may be recovered")
    recovered = []
    for n in manifest["spec"]["episode_ids"]:
        dest = root / "episodes" / f"{n:04d}"
        original = load(dest / "summary.json", {})
        if original.get("status") != "unscored" or "missing executor receipt" not in original["reason"]:
            continue
        d = dest / "attempts" / f"{load(dest / 'current.json')['attempt']:04d}"
        # Match the sensor stream, then verify the simulator session and task independently.
        ids = {
            e["source_observation_id"].partition(":")[0]
            for e in read_events(d / "events.jsonl")
            if e.get("source_observation_id")
        }
        if len(ids) != 1:
            continue
        sid = ids.pop()
        if len(sid) != 32 or not set(sid) <= set("abcdef1234567890"):
            continue
        folders = []
        for final in (root / "runtime").glob("*/*/final_observation.json"):
            if load(final, {}).get("observation_id", "").partition(":")[0] == sid:
                folders.append(final.parent)
        if len(folders) != 1:
            continue
        folder = folders[0]
        raw = load(folder / "result.json", {})
        if (
            not load(folder / "physics_complete.json", {}).get("ready")
            or raw.get("session_id") != folder.name
            or raw.get("episode_id") != episode(n)["sdk_id"]
            or original["episode_id"] != raw["episode_id"]
            or raw.get("status") != "completed"
            or not raw.get("evaluator_live_replay_match")
        ):
            continue
        task = dict(
            index=n - 1,
            episode_id=original["episode_id"],
            scene_id=episode(n)["sdk_scene"],
            task_family=episode(n)["family"],
            instruction=episode(n)["instruction"],
        )
        row = export(dataset(), task, folder, raw, d, True)
        save(
            d / "recovery.json",
            dict(
                original_export=original,
                recording=folder.relative_to(root).as_posix(),
                recovered_at=now(),
                reason="terminal result arrived during action handoff",
                same_attempt=True,
            ),
        )
        save(
            d / "execution.json",
            {
                k: raw[k]
                for k in (
                    "status",
                    "finish_reason",
                    "episode_id",
                    "env_steps",
                    "evaluator_live_replay_match",
                    "session_id",
                )
            },
        )
        row["reexported"] = True
        publish(d, row)
        recovered.append({"number": n, "reason": row["reason"], "replay_match": row["replay_match"]})
    status = load(root / "status.json")
    if status["status"] not in {"queued", "running"}:
        report = summarize(root)
        if report["micro"]["scored"] == report["micro"]["selected"] and status["status"] == "partial":
            save(
                root / "status.json",
                dict(status, prior_status="partial", status="completed", updated=now()),
            )
    return recovered


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("path", type=Path)
    print(json.dumps(recover(p.parse_args().path.resolve())))
