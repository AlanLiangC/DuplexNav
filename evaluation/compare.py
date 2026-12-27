"""Read-only paired analysis of immutable Local Deployment artifacts.

Each number contributes its current published attempt once, with missing or
unscored cases reported separately. No directory opened here is a policy input.
"""

from __future__ import annotations

import argparse
import itertools
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from evaluation.reports import csv_file, quantile, rates, ratio, read_events
from memory.journal import load, save


def distribution(values):
    v = [float(n) for n in values if n is not None and np.isfinite(n)]
    return dict(
        n=len(v), mean=round(sum(v) / len(v), 4) if v else None, p50=quantile(v, 0.5), p95=quantile(v)
    )


def paired(before, after, seed=42, bootstraps=5000):
    """Cluster resampling, with the same sampled scenes for both strategies."""
    a = {r["number"]: r for r in before}
    b = {r["number"]: r for r in after}
    if len(a) != len(before) or len(b) != len(after):
        raise ValueError("duplicate task number")
    scores = defaultdict(list)
    switched = Counter()
    changes = []
    for n in sorted(a.keys() & b.keys()):
        x, y = a[n], b[n]
        if (x["scene"], x["family"], x["sdk_id"]) != (y["scene"], y["family"], y["sdk_id"]):
            raise ValueError(f"mismatched task identity #{n}")
        if not all(row["status"] == "completed" and row["success"] is not None for row in [x, y]):
            continue
        if x["possible"] != y["possible"]:
            raise ValueError(f"mismatched rubric #{n}")
        delta = y["success"] - x["success"]
        gain = y["earned"] - x["earned"]
        k = (
            "gained"
            if delta > 0
            else "lost"
            if delta < 0
            else "both_successful"
            if x["success"]
            else "both_failed"
        )
        switched[k] += 1
        scores[x["scene"]].append((delta, gain, 1, x["possible"]))
        if delta:
            changes.append(dict(number=n, delta=delta))
    stats = dict(
        selected_a=len(a),
        selected_b=len(b),
        shared=len(a.keys() & b.keys()),
        scored_pairs=sum(switched.values()),
        clusters=len(scores),
        gained=switched["gained"],
        lost=switched["lost"],
        both_successful=switched["both_successful"],
        both_failed=switched["both_failed"],
        delta_sr=None,
        delta_score_fraction=None,
        delta_sr_ci95=None,
        delta_score_ci95=None,
        changes=changes,
    )
    if not scores:
        return stats
    per_scene = np.asarray([np.sum(scores[k], axis=0) for k in sorted(scores)])
    total = per_scene.sum(axis=0)
    stats.update(delta_sr=float(total[0] / total[2]), delta_score_fraction=float(total[1] / total[3]))
    if len(scores) > 1:
        rng = np.random.default_rng(seed)
        sampled = rng.integers(0, len(scores), size=(bootstraps, len(scores)))
        values = per_scene[sampled].sum(axis=1)
        stats.update(
            delta_sr_ci95=np.quantile(values[:, 0] / values[:, 2], [0.025, 0.975]).tolist(),
            delta_score_ci95=np.quantile(values[:, 1] / values[:, 3], [0.025, 0.975]).tolist(),
        )
    return stats


def audit(root):
    manifest = load(root / "manifest.json")
    spec = manifest["spec"]
    status = load(root / "status.json")
    if spec["mode"] != "home10_eval" or status["status"] not in {
        "completed",
        "partial",
        "aborted",
        "failed",
    }:
        raise ValueError("only completed or interrupted, non-interactive runs can be compared here")
    if set(spec["episode_ids"]) != {r["number"] for r in manifest["selection"]}:
        raise ValueError("manifest and selection differ")
    rows = []
    reasons = Counter()
    vision_types = Counter()
    times = defaultdict(list)
    errors = Counter()
    checks = Counter()
    for selected in manifest["selection"]:
        n = selected["number"]
        p = root / "episodes" / f"{n:04d}"
        latest = load(p / "current.json", {}).get("attempt", 0)
        directory = p / "attempts" / f"{latest:04d}"
        summary = load(p / "summary.json", {})
        row = dict(
            number=n,
            run=root.name,
            sdk_id=selected["sdk_id"],
            scene=selected["scene"],
            family=selected["family"],
            attempts=latest,
            status=summary.get("status", "unfinished" if latest else "not_run"),
            success=summary.get("success"),
            earned=summary.get("earned"),
            possible=summary.get("possible"),
            reason=summary.get("reason"),
            steps=summary.get("steps"),
            replay_match=summary.get("replay_match"),
        )
        if summary.get("episode_id", row["sdk_id"]) != row["sdk_id"] or summary != load(
            directory / "summary.json", {}
        ):
            raise ValueError(f"inconsistent published result {root.name} #{n}")
        if row["status"] != "completed" or row["success"] is None:
            rows.append(row)
            continue
        counts = Counter()
        nav, vision, geometry, depth = [], [], [], []
        first_ns = last_ns = None
        seq = 0
        for event in read_events(directory / "events.jsonl"):
            seq += 1
            kind, payload = event["kind"], event["payload"]
            if event["seq"] != seq or event["run_id"] != manifest["run_id"]:
                errors["journal_integrity"] += 1
            ns = event["wall_monotonic_ns"]
            first_ns = ns if first_ns is None else first_ns
            last_ns = ns
            counts[kind] += 1
            if kind == "vision.result":
                vision_types[payload["tool"]] += 1
                vision.append(payload.get("latency_ms", 0))
                errors["vision"] += int(bool(payload.get("error")))
                if payload.get("error"):
                    errors["vision:" + str(payload["error"])[:80]] += 1
            elif kind == "geometry.estimate":
                geometry.append(payload["latency_ms"])
                # Earlier snapshots logged only the full geometry duration.
                # A frame can require multiple depth estimates for registration.
                if "depth_requests" in payload:
                    counts["depth_requests"] += payload["depth_requests"]
                    checks["depth_requests"] += payload["depth_requests"]
                    depth.append(payload["depth_ms"])
                else:
                    checks["unmetered_geometry"] += 1
                checks["floor_seen"] += int(payload["floor"])
                checks["anchor_matches"] += int(payload["anchor_match"])
                counts["anchor_matches"] += int(payload["anchor_match"])
                if "landmark_step" in payload:
                    counts["landmark_matches"] += 1
                    checks["landmark_matches"] += 1
                checks["geometry_" + str(payload.get("estimate", "start"))] += 1
            elif kind == "navigation.return":
                checks["home_" + str(payload["reason"]).removeprefix("home_")] += 1
            elif kind == "nav.prediction":
                nav.append(payload["latency_ms"])
                times["nav_roundtrip_ms"].append(payload.get("roundtrip_ms"))
            elif kind == "action.submitted":
                ticket = payload.get("ticket")
                if ticket is None:
                    errors["missing_ticket"] += 1
                elif any(
                    ticket[k] != event[k]
                    for k in ("episode_epoch", "goal_version", "session_id", "source_observation_id")
                ):
                    errors["stale_action"] += 1
            elif kind == "policy.stats":
                checks["history_frames"] += payload["history_frames"]
                checks["missing_intervals"] += payload["missing_intervals"]
                checks["reconnects"] += payload["reconnects"]
        if not row["success"]:
            reasons[row["reason"]] += 1
        checks["journaled"] += int(bool(seq))
        checks["replay_match"] += int(row["replay_match"] is True)
        checks["command_events"] += counts["command.received"]
        checks["video"] += int((directory / "playback.mp4").is_file())
        checks["trajectory"] += int((directory / "trajectory.csv").is_file())
        checks["actions"] += counts["action.submitted"]
        checks["search_exhausted"] += counts["stage.abandoned"]
        checks["terminal_events"] += counts["episode.ended"]
        checks["stale_candidates_rejected"] += counts["action.discarded"]
        checks["episodes_with_authored_stop"] += int(bool(counts["stage.stop_candidate"]))
        checks["sdk_reexported"] += int((directory / "recovery.json").is_file())
        metrics = load(directory / "metrics.json", {})
        if metrics.get("SR") != row["success"]:
            errors["metrics_disagree"] += 1
        for k in ("graph_SPL", "OSR", "TL_m"):
            times[k].append(metrics.get(k))
        times["nav_ms"].extend(nav)
        times["vision_ms"].extend(vision)
        times["geometry_ms"].extend(geometry)
        if len(depth) == len(geometry):
            times["depth_ms_per_estimate"].extend(depth)
            times["depth_requests_per_episode"].append(counts["depth_requests"])
        times["geometry_calls_per_episode"].append(len(geometry))
        times["vision_calls_per_episode"].append(len(vision))
        times["decision_frames"].append(counts["observation.decision"])
        wall = round((last_ns - first_ns) / 1e9, 4) if first_ns is not None else None
        times["policy_session_s"].append(wall)
        row.update(
            rgb_count=summary.get("rgb_count"),
            actions=counts["action.submitted"],
            graph_SPL=metrics.get("graph_SPL"),
            OSR=metrics.get("OSR"),
            TL_m=metrics.get("TL_m"),
            policy_session_s=wall,
            decisions=counts["observation.decision"],
            nav_calls=len(nav),
            vision_calls=len(vision),
            geometry_calls=len(geometry),
            depth_requests=counts["depth_requests"] if len(depth) == len(geometry) else None,
            depth_total_ms=round(sum(depth), 2) if len(depth) == len(geometry) else None,
            anchor_matches=counts["anchor_matches"],
            landmark_matches=counts["landmark_matches"],
            return_checks=counts["navigation.return"],
            abandoned=counts["stage.abandoned"],
            nav_total_ms=round(sum(nav), 2),
            vision_total_ms=round(sum(vision), 2),
            geometry_total_ms=round(sum(geometry), 2),
            nav_p95_ms=quantile(nav),
            vision_p95_ms=quantile(vision),
            geometry_p95_ms=quantile(geometry),
        )
        rows.append(row)
    for name in ("nav_ms", "vision_ms", "geometry_ms", "depth_ms"):
        key = name.split("_")[0] + "_total_ms"
        times[key] = [r[key] for r in rows if key in r]
    info = dict(
        profile=spec["policy_profile"],
        release=manifest["release"],
        sdk=manifest["sdk"],
        seed=spec["seed"],
        arc_limit_m=spec["arc_limit_m"],
        observer=spec["observer"],
        stop_rule=spec.get("stop_rule", "verified") if spec["policy_profile"] == "duplex" else None,
        room_search=spec.get("room_search", False),
        source_sha256=manifest["source_sha256"],
        config_sha256=manifest["config_sha256"],
        dataset=manifest["dataset"],
        status=status["status"],
        counts=Counter(r["status"] for r in rows),
        retries=sum(max(r["attempts"] - 1, 0) for r in rows),
        micro=rates(rows),
        latency_and_metrics={k: distribution(x) for k, x in times.items()},
        vision_tools=vision_types,
        checks=checks,
        errors=errors,
        failure_reasons=reasons,
    )
    for key in ("scene", "family"):
        info["by_" + key] = {
            v: rates([r for r in rows if r[key] == v]) for v in sorted({r[key] for r in rows})
        }
    valid = [f["sr"] for f in info["by_family"].values() if f["sr"] is not None]
    info["macro_sr"] = ratio(sum(valid), 6) if len(valid) == 6 else None
    return info, rows


def analyze(roots, out, *, seed=42):
    tables = {}
    result = dict(scene_resamples=5000, bootstrap_seed=seed, runs={}, comparisons=[])
    for root in roots:
        info, rows = audit(root)
        if tables:
            first = next(iter(result["runs"].values()))
            if root.name in tables or any(
                info[k] != first[k] for k in ("sdk", "dataset", "seed", "release")
            ):
                raise ValueError("requires distinct runs with matched data, SDK, release and seed")
        tables[root.name] = rows
        result["runs"][root.name] = info
        print(root.name, info["micro"], info["checks"], info["errors"], flush=True)
    for a, b in itertools.combinations(tables, 2):
        before, after = tables[a], tables[b]
        test = paired(before, after, seed)
        for column in ("family", "scene"):
            test["by_" + column] = {}
            for key in sorted({r[column] for r in before + after}):
                x = [r for r in before if r[column] == key]
                y = [r for r in after if r[column] == key]
                stats = paired(x, y, seed)
                del stats["changes"]
                test["by_" + column][key] = stats
        test.update(a=a, b=b)
        result["comparisons"].append(test)
    out.mkdir(parents=True, exist_ok=True)
    save(out / "comparison.json", result)
    full = [r for table in tables.values() for r in table]
    fields = list(dict.fromkeys(k for row in full for k in row))
    csv_file(out / "episodes.csv", full, fields)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    data = analyze(args.roots, args.out, seed=args.seed)
    for row in data["comparisons"]:
        print(
            json.dumps(
                {
                    k: row[k]
                    for k in ("a", "b", "scored_pairs", "delta_sr", "delta_sr_ci95", "gained", "lost")
                }
            )
        )


if __name__ == "__main__":
    main()
