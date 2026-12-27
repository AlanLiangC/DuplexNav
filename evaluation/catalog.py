"""Trusted Home10 indexer. Neither this module nor its output is used by the policy."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
from collections import Counter
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

from local400.setup import FAMILIES, RELEASE
from xvi_navbench.tasks.dataset import Dataset
from xvinavbench_server.cli import _HF_SCENE_MAP, _ensure_hf_runtime, _ensure_hf_scenes

HOME = Path(os.environ.get("XVI_HOME", ".local/data/XVI-Home10")).resolve()
ANNOTATIONS = HOME / "home10_annotations_data.zip"
RUNTIME = HOME / "runtime" / "data"
CATALOG = HOME / "catalog.json"
SCENES = {
    "Scene" + k: n
    for k, n in zip(
        ("033", "046", "048", "059", "063", "078", "080", "084", "086", "095"),
        (25, 60, 62, 34, 28, 37, 39, 19, 51, 45),
        strict=True,
    )
}
EXPECTED = "da4c4da10c0634c78c530c8b61d4f0d05b31f70d4543d4393e6f2ea4d75d12d3"


@lru_cache(maxsize=1)
def dataset() -> Dataset:
    return Dataset(str(RUNTIME), release=str(RUNTIME / "releases" / RELEASE))


def annotations() -> list[dict]:
    with ZipFile(ANNOTATIONS) as z:
        return [json.loads(line) for line in z.read("dataset/releases/home10/episodes.jsonl").splitlines()]


def family(record):
    name = record.get("instruction_family") or record["task_type"]
    return "instruction_following" if name == "route_guided" else name


def require(condition: bool, context: str):
    if not condition:
        raise ValueError("Home10 data contract mismatch: " + context)


def build(*, sdk_csv: Path | None = None) -> dict:
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=HOME, check=True)
    _ensure_hf_runtime(HOME)
    _ensure_hf_scenes(HOME)
    release = json.loads((HOME / "release.json").read_text())
    require(release["families"] == FAMILIES and release["episodes"] == 400, "release.json")
    ds = dataset()
    require(ds.fingerprint == EXPECTED, "pinned runtime version")
    require(ds.validate(assets=True, scope="runtime")["valid"], "SDK runtime asset validation")
    raw = [json.loads(s) for s in (ds.release / "episodes.jsonl").read_text().splitlines()]
    records = annotations()
    if sdk_csv:
        with sdk_csv.open(encoding="utf-8-sig") as f:
            sdk_rows = list(csv.DictReader(f))
        require(len(sdk_rows) == 400, "SDK list length")
    episodes = []
    with ZipFile(ANNOTATIONS) as z:
        for n, (r, s, e) in enumerate(zip(records, raw, ds.episodes, strict=True), 1):
            cls = family(r)
            scene = r["scene_id"]
            require(r["id"] == s["id"] == e["episode_id"], f"#{n} identity")
            require(_HF_SCENE_MAP[scene] == s["scene_id"] == e["scene_id"], f"#{n} scene")
            require(r["instruction"] == s["instruction"] == e["instruction"], f"#{n} instruction")
            require(r["start"] == s["start"], f"#{n} start pose")
            require(cls == e["metadata"]["task_family"], f"#{n} family")
            if sdk_csv:
                row = sdk_rows[n - 1]
                require(
                    (
                        int(row["number"]),
                        row["episode_id"],
                        row["scene_id"],
                        row["task_family"],
                        row["instruction"],
                    )
                    == (n, e["episode_id"], e["scene_id"], cls, r["instruction"]),
                    f"SDK CLI #{n}",
                )
            preview = "missing"
            if r.get("start_image"):
                z.getinfo("dataset/" + r["start_image"])
                preview = "matched" if r["start_image_pose_matches_current"] else "historical"
            episodes.append(
                dict(
                    number=n,
                    release_id=r["id"],
                    episode_id=r["episode_id"],
                    scene=scene,
                    sdk_id=e["episode_id"],
                    sdk_scene=e["scene_id"],
                    family=cls,
                    instruction=r["instruction"],
                    instruction_zh=r.get("instruction_zh"),
                    preview=preview,
                )
            )
    require(len({e["sdk_id"] for e in episodes}) == len(episodes) == 400, "400 unique IDs")
    require(Counter(e["scene"] for e in episodes) == SCENES, "scene totals")
    require(Counter(e["family"] for e in episodes) == FAMILIES, "family totals")
    counts = Counter(e["preview"] for e in episodes)
    require(counts == {"matched": 359, "historical": 29, "missing": 12}, "preview counts")
    result = dict(
        release=RELEASE,
        fingerprint=ds.fingerprint,
        annotation_hash=hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest(),
        sdk_list_verified=bool(sdk_csv),
        families=FAMILIES,
        scenes=SCENES,
        previews=counts,
        episodes=episodes,
    )
    tmp = CATALOG.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    tmp.replace(CATALOG)
    return result


@lru_cache(maxsize=1)
def catalog() -> dict:
    data = json.loads(CATALOG.read_text())
    require(data["fingerprint"] == EXPECTED, "catalog fingerprint")
    return data


def episode(number: int) -> dict:
    if not 1 <= number <= 400:
        raise KeyError(number)
    item = catalog()["episodes"][number - 1]
    require(item["number"] == number, "catalog order")
    return item


@lru_cache(maxsize=1)
def _preview_index():
    return [record.get("start_image") for record in annotations()]


def preview(number: int) -> bytes:
    if episode(number)["preview"] == "missing":
        raise FileNotFoundError("missing start image")
    with ZipFile(ANNOTATIONS) as z:
        return z.read("dataset/" + _preview_index()[number - 1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk-csv", type=Path)
    result = build(sdk_csv=parser.parse_args().sdk_csv)
    print(json.dumps({k: v for k, v in result.items() if k != "episodes"}, indent=2))
