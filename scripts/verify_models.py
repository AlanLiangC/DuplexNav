"""Verify locally cached weights and tokenizer files against the pinned inventories."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fetch import REPOS, ROOT, check

OVERRIDES = dict(vision="VISION_WEIGHTS", stimuli="TTS_WEIGHTS", nav="LIGHTNAV_WEIGHTS")
LOCK = Path(__file__).resolve().parents[1] / "configs/locks/models.json"


def verify(work):
    kind, name, info, quick = work
    base = Path(os.environ.get(OVERRIDES.get(kind, ""), ROOT / REPOS[kind][2])).resolve()
    path = base / name
    # Shared Hugging Face snapshots can contain references to a common blob.
    if not path.is_file() or path.stat().st_size != info["size"]:
        return False
    return quick or check(path, info)


def main():
    lock = json.loads(LOCK.read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="Verify size and presence only")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("models", nargs="*")
    args = parser.parse_args()
    report = {"full_hash": not args.quick, "inputs": {}}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for kind in args.models or lock.keys():
            if kind not in lock or lock[kind]["revision"] != REPOS[kind][1]:
                parser.error(f"Missing pin or mismatched revision: {kind}")
            entries = lock[kind]["files"]
            work = [(kind, n, info, args.quick) for n, info in entries.items()]
            bad = [name for name, ok in zip(entries, pool.map(verify, work), strict=True) if not ok]
            size = sum(entry["size"] for entry in entries.values())
            report["inputs"][kind] = dict(
                revision=REPOS[kind][1], file_count=len(entries), bytes=size, mismatches=bad
            )
            print(f"{kind}: {len(entries)} files, {size:,} bytes, {len(bad)} mismatches", bad, flush=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    if any(x["mismatches"] for x in report["inputs"].values()):
        raise SystemExit(
            "Missing or invalid model files. Check the path, then restore the pinned revision."
        )


if __name__ == "__main__":
    main()
