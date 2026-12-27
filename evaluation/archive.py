"""Audit published benchmark attempts without starting any inference.

Decode H.264 to a null sink, verify the relationship between observation and
physics clocks, compare SQLite and JSONL, and preserve the distinction between
an SDK decision and an acknowledged motion. No archive files are modified.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from evaluation.reports import csv_file, read_events
from evaluation.runner import config_hash, source_hash
from memory.journal import load, save


def probe_movie(path, decode):
    raw = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,nb_frames,duration,r_frame_rate,codec_name",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    info = json.loads(raw.stdout)["streams"][0]
    frames = int(info["nb_frames"])
    if decode:
        raw = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-progress",
                "pipe:1",
                "-nostats",
                "-threads",
                "1",
                "-i",
                str(path),
                "-map",
                "0:v:0",
                "-fps_mode",
                "passthrough",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        )
        total = [int(s.partition("=")[2]) for s in raw.stdout.splitlines() if s.startswith("frame=")]
        if not total or total[-1] != frames or "progress=end" not in raw.stdout:
            raise ValueError("decoded frame count differs")
    if (
        (info["width"], info["height"]) != (640, 480)
        or info["codec_name"] != "h264"
        or Fraction(info["r_frame_rate"]) != 10
        or abs(float(info["duration"]) - frames / 10) > 0.001
    ):
        raise ValueError("movie encoding or presentation time")
    return frames


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def review_receipts(log, decisions):
    policy = [e["payload"]["action"] for e in log if e["kind"] == "action.submitted"]
    rejected = [e for e in log if e["kind"] == "action.rejected"]
    issued = []
    for d in decisions:
        if "frame_step" not in d:
            continue
        if d.get("stop"):
            if d["actions"]:
                raise ValueError("simultaneous movement and stop")
            issued.append("STOP")
        elif len(d["actions"]) == 1:
            issued.extend(d["actions"])
        else:
            raise ValueError("expected one action at a time")
    if not issued or issued[: len(policy)] != policy:
        raise ValueError("policy and SDK actions disagree")
    if rejected:
        if (
            len(rejected) != 1
            or rejected[0]["payload"]["reason"] != "executor_already_finished"
            or issued[len(policy) :] != [rejected[0]["payload"]["action"]]
            or any(e["kind"] == "action.submitted" and e["seq"] > rejected[0]["seq"] for e in log)
        ):
            raise ValueError("terminal rejection differs from final SDK request")
    return len(issued), len(policy), len(rejected)


def verify(root, row, decode):
    n = row["number"]
    ep = root / "episodes" / f"{n:04d}"
    item = dict(number=n, run=root.name, ok=False, warning=None, error=None)
    try:
        current = load(ep / "current.json")["attempt"]
        attempt = ep / "attempts" / f"{current:04d}"
        summary = load(attempt / "summary.json")
        if summary != load(ep / "summary.json") or summary["status"] != "completed":
            raise ValueError("incomplete attempt or unpublished summary")
        execution = load(attempt / "execution.json")
        metrics = load(attempt / "metrics.json")
        steps = summary["steps"]
        if not (
            summary["number"] == n
            and row["sdk_id"] == summary["episode_id"] == execution["episode_id"]
            and row["instruction"] == summary["instruction"]
            and summary["session_id"] == execution["session_id"]
            and execution["env_steps"] == steps
            and execution["evaluator_live_replay_match"] is True
            and summary["replay_match"] is True
            and summary["success"] in (0, 1)
            and metrics["SR"] == summary["success"]
        ):
            raise ValueError("scoring or task identity")
        item.update(attempt=current, steps=steps, session=execution["session_id"])
        movie = attempt / "playback.mp4"
        frames = probe_movie(movie, decode)
        item.update(frames=frames, seconds=frames / 10, movie_bytes=movie.stat().st_size)
        if frames != math.ceil(steps / 5) + 1:
            raise ValueError("movie frame count does not match physics duration")
        trajectory = attempt / "trajectory.csv"
        with trajectory.open("rb") as f:
            next(f)
            count = 0
            for count, line in enumerate(f, 1):
                step, t, _ = line.split(b",", 2)
                if int(step) != count or abs(float(t) - count / 50) > 1e-5:
                    raise ValueError("trajectory clock or missing steps")
        if count != steps:
            raise ValueError("trajectory length")
        journal = attempt / "events.jsonl"
        log = list(read_events(journal))
        if (
            not log
            or log[-1]["kind"] != "episode.ended"
            or any(
                i != e["seq"] or e["run_id"] != root.name or e["kind"] == "command.received"
                for i, e in enumerate(log, 1)
            )
        ):
            raise ValueError("journal sequence, unexpected command or missing end")
        db = attempt / "episode.sqlite"
        wal = db.with_name("episode.sqlite-wal")
        if wal.exists() and wal.stat().st_size:
            raise ValueError("uncheckpointed database")
        conn = sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("SQLite integrity")
            ids = [e["event_id"] for e in log]
            stored = [i for (i,) in conn.execute("select event_id from events order by seq")]
            if ids != stored:
                raise ValueError("SQLite and JSONL event IDs disagree")
        finally:
            conn.close()
        decisions = attempt / "decisions.jsonl"
        issued, submitted, rejected = review_receipts(log, read_events(decisions))
        item.update(events=len(log), sdk_decisions=issued, submitted=submitted, rejected=rejected)
        if rejected:
            item["warning"] = "executor rejected the final SDK request after termination"
        if issued != submitted + rejected:
            item["warning"] = "final SDK decision without policy acknowledgement"
            recovery = load(attempt / "recovery.json", {})
            if (
                issued != submitted + 1
                or recovery.get("original_export", {}).get("status") != "unscored"
                or Path(recovery.get("recording", "")).name != execution["session_id"]
            ):
                raise ValueError("unexplained receipt discrepancy")
        for name in (
            "summary.json",
            "execution.json",
            "metrics.json",
            "events.jsonl",
            "decisions.jsonl",
            "trajectory.csv",
            "episode.sqlite",
            "playback.mp4",
        ):
            item[name + "_sha256"] = digest(attempt / name)
        item["ok"] = True
    except (
        KeyError,
        IndexError,
        OSError,
        TypeError,
        ValueError,
        sqlite3.Error,
        subprocess.SubprocessError,
        StopIteration,
    ) as exc:
        item["error"] = f"{type(exc).__name__}: {exc}"[:400]
    return item


def audit(roots, output, workers, decode):
    rows = []
    reports = {}
    output.mkdir(parents=True, exist_ok=True)
    for path in roots:
        root = path.resolve()
        m = load(root / "manifest.json")
        selected = m["selection"]
        if (
            root.name in reports
            or m["spec"]["mode"] != "home10_eval"
            or load(root / "status.json")["status"] != "completed"
            or m["source_sha256"] != source_hash(root / "source")
            or m["config_sha256"] != config_hash(m["spec"])
            or [r["number"] for r in selected] != m["spec"]["episode_ids"]
            or len({r["number"] for r in selected}) != len(selected)
        ):
            raise ValueError(f"invalid benchmark or changed snapshot: {root.name}")

        def single(row, root=root):
            return verify(root, row, decode)

        with ThreadPoolExecutor(workers) as pool:
            batch = []
            for item in pool.map(single, selected):
                batch.append(item)
                if item["error"] or item["warning"]:
                    print(root.name, item["number"], item["error"], item["warning"], flush=True)
                if len(batch) % 50 == 0:
                    print(root.name, len(batch), "/", len(selected), flush=True)
        sessions = [r["session"] for r in batch if r.get("session")]
        report = dict(
            selected=len(batch),
            verified=sum(r["ok"] for r in batch),
            duplicate_sessions=len(sessions) - len(set(sessions)),
            errors=Counter(r["error"] for r in batch if r["error"]),
            warnings=Counter(r["warning"] for r in batch if r["warning"]),
            manifest_sha256=digest(root / "manifest.json"),
            source_sha256=m["source_sha256"],
            decode=decode,
            **{
                k: sum(r.get(k, 0) for r in batch)
                for k in (
                    "frames",
                    "steps",
                    "movie_bytes",
                    "events",
                    "sdk_decisions",
                    "submitted",
                    "rejected",
                )
            },
        )
        rows.extend(batch)
        reports[root.name] = report
        print(root.name, report, flush=True)
        csv_file(output / "checksums.csv", rows, list(dict.fromkeys(k for r in rows for k in r)))
        save(output / "integrity.json", reports)
    return all(not r["errors"] and not r["duplicate_sessions"] for r in reports.values())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("runs", nargs="+", type=Path)
    p.add_argument("--out", type=Path, default=Path("artifacts/verification/integrity"))
    p.add_argument("--workers", type=int, choices=range(1, 33), default=8)
    p.add_argument("--metadata-only", action="store_true")
    a = p.parse_args()
    raise SystemExit(0 if audit(a.runs, a.out, a.workers, not a.metadata_only) else 1)
