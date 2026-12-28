"""Index local DuplexNav results without copying user instructions or media.

This is a discovery index, not an integrity verdict. Use evaluation.archive for
the full trajectory, SQLite, event and video verification.
"""

from __future__ import annotations

import argparse
import hashlib
import re
from collections import Counter
from pathlib import Path

from evaluation.reports import csv_file
from memory.journal import load

FIELDS = (
    "scope run_id mode profile stop_rule room_search seed arc_m observer origin release status "
    "selected scored successful earned possible retries controls opening_kind "
    "created_utc source_sha256 config_sha256 manifest_sha256 run_path report"
).split()


def entries(artifacts: Path):
    roots = {"main": artifacts / "runs"}
    verify = artifacts / "verification"
    for key, folder in (("rebuild", "rebuild/runs"), ("repeat", "repeat"), ("isolated", "isolated")):
        roots[key] = verify / folder
    for scope, root in roots.items():
        for manifest in sorted(root.glob("*/*/manifest.json")):
            if not manifest.resolve().is_relative_to(root.resolve()):
                raise ValueError("manifest outside local result root")
            run = manifest.parent
            m = load(manifest)
            s = m["spec"]
            if (
                run.name != m["run_id"]
                or run.parent.name != s["mode"]
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", run.name)
            ):
                raise ValueError(f"unmatched experiment identity in {run}")
            numbers = s["episode_ids"]
            if len(set(numbers)) != len(numbers) or [x["number"] for x in m["selection"]] != numbers:
                raise ValueError(f"task manifest differs from selection in {run}")
            summary = load(run / "analysis.json", {})
            status = load(run / "status.json", {}).get("status", "missing")
            micro = summary.get("micro") or {}
            if s["mode"] == "abotn":
                micro = dict(
                    selected=len(numbers),
                    scored=summary.get("scored", 0),
                    successful=sum(r["successful"] for r in summary.get("splits", {}).values()),
                )
            rel = run.relative_to(artifacts)
            profile = s["policy_profile"]
            if micro and micro["selected"] != len(numbers):
                raise ValueError(f"result count does not match selection in {run}")
            row = dict(
                scope=scope,
                run_id=run.name,
                mode=s["mode"],
                profile=profile,
                stop_rule=s.get("stop_rule", "verified") if profile == "duplex" else "",
                room_search=s.get("room_search", False) if profile == "duplex_spatial" else "",
                seed=s.get("seed", ""),
                arc_m=s["arc_limit_m"],
                observer=s.get("observer", ""),
                origin=m.get("repeated_from", {}).get("run_id", ""),
                release=m["release"],
                status=status,
                selected=len(numbers),
                retries=summary.get("retry_count"),
                controls=len(s.get("interventions", [])),
                opening_kind=(s.get("opening") or {}).get("kind", ""),
                created_utc=m["created"],
                source_sha256=m.get("source_sha256", ""),
                config_sha256=m.get("config_sha256", ""),
                manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
                run_path=str(rel),
                report=str(rel / "report.html") if (run / "report.html").is_file() else "",
                **{k: micro.get(k) for k in ("scored", "successful", "earned", "possible")},
            )
            # Run names can begin with a dash. Do not export formula-like cells.
            yield {
                k: ("'" + x if isinstance(x, str) and x.startswith(("=", "+", "-", "@")) else x)
                for k, x in row.items()
            }


def build(artifacts):
    rows = sorted(entries(artifacts), key=lambda r: r["created_utc"])
    if not rows:
        raise ValueError("no local DuplexNav runs found")
    print(len(rows), "runs", dict(Counter(r["status"] for r in rows)))
    csv_file(artifacts / "inventory.csv", rows, FIELDS)
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    build(p.parse_args().artifacts)
