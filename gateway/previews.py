"""Optional Web-only reset previews, validated against independent complete runs.

Neither the overlay nor the unmodified preview package is a policy input.
No reports, annotations, final frames or simulator metadata are copied.
"""

from __future__ import annotations

import argparse
import hashlib
import io
from functools import lru_cache
from pathlib import Path

from PIL import Image

from evaluation.catalog import catalog
from evaluation.runner import LOCAL
from memory.journal import atomic, load, save

BASE = LOCAL / "start-previews"


def index(roots: list[Path], out: Path = BASE):
    idx = catalog()
    if len({p.resolve() for p in roots}) < 2:
        raise ValueError("expected two separate Home10 runs")
    runs = []
    for root in roots:
        doc = load(root / "manifest.json")
        if (
            doc["dataset"] != idx["fingerprint"]
            or doc["spec"]["mode"] != "home10_eval"
            or doc["run_id"] in runs
            or load(root / "status.json")["status"] != "completed"
            or {r["sdk_id"] for r in doc["selection"]} != {r["sdk_id"] for r in idx["episodes"]}
        ):
            raise ValueError(f"{root.name} is not a complete run for this release")
        runs.append(doc["run_id"])
    files = {}
    out.mkdir(parents=True, exist_ok=True)
    for row in idx["episodes"]:
        n = row["number"]
        digests = set()
        for root in roots:
            path = root / "episodes" / f"{n:04d}"
            folder = path / "attempts" / f"{load(path / 'current.json')['attempt']:04d}"
            summary = load(folder / "summary.json")
            if summary["episode_id"] != row["sdk_id"] or summary["status"] != "completed":
                raise ValueError(f"episode mismatch in {root.name} #{n}")
            jpeg = (folder / "frames/00000000.jpg").read_bytes()
            digests.add(hashlib.sha256(jpeg).hexdigest())
        if len(digests) != 1:
            raise ValueError(f"reset RGB differs for #{n}")
        with Image.open(io.BytesIO(jpeg)) as im:
            if im.format != "JPEG" or im.size != (640, 480):
                raise ValueError(f"unexpected head camera for #{n}")
            im.verify()
        digest = digests.pop()
        atomic(out / (digest + ".jpg"), jpeg)
        files[str(n)] = digest
    result = dict(dataset=idx["fingerprint"], source_runs=runs, step=0, files=files)
    save(out / "index.json", result)
    return result


@lru_cache(maxsize=1)
def _verified(path, stamp):
    doc = load(path / "index.json", {})
    if doc.get("dataset") != catalog()["fingerprint"] or doc.get("step") != 0:
        return {}
    return {
        int(k): h
        for k, h in doc.get("files", {}).items()
        if k.isdecimal()
        and isinstance(h, str)
        and len(h) == 64
        and all(c in "0123456789abcdef" for c in h)
        and (path / (h + ".jpg")).is_file()
    }


def available(path=BASE):
    try:
        return _verified(path, (path / "index.json").stat().st_mtime_ns)
    except FileNotFoundError:
        return {}


def picture(n, path=BASE):
    digest = available(path).get(n)
    if not digest:
        return None
    data = (path / (digest + ".jpg")).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("reset preview checksum mismatch")
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("runs", type=Path, nargs="+")
    result = index(cli.parse_args().runs)
    print(f"Verified {len(result['files'])} reset frames across {len(result['source_runs'])} runs.")
