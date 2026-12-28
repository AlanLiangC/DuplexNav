"""ABotN resources. The catalog reads public task identities only, never the reference path for control."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(os.getenv("DUPLEX_ROOT", Path(__file__).resolve().parents[2])).resolve()
PROJECTS = ROOT.parent.parent
WALKER = Path(os.getenv("AL_WALKER_ROOT", PROJECTS / "Code_World/AL_Walker")).resolve()
EDEN = WALKER / ".eden"
RUNTIME = EDEN / "abotn_bench"
UPSTREAM = Path(os.getenv("ABOTN_REPO", RUNTIME / "ABot-Navigation")).resolve()
DATA = Path(
    os.getenv("ABOTN_DATASET_ROOT", PROJECTS.parent / "Datasets/ABotN-PointBench/datasets")
).resolve()
SCENES = Path(os.getenv("ABOTN_SCENES_ROOT", RUNTIME / "scenes_unified")).resolve()
PYTHON = Path(
    os.getenv(
        "ABOTN_PYTHON", EDEN / f"python/cpython-3.12.13-linux-{platform.machine()}-gnu/bin/python3.12"
    )
)
SPLITS = {
    "outdoor": "ABotN-PointBench/Outdoor",
    "indoor": "ABotN-PointBench/Indoor",
    "poi": "ABotN-POIBench",
}
LABELS = {"outdoor": "PointBench Outdoor", "indoor": "PointBench Indoor", "poi": "POIBench"}


def use_sdk():
    if not (UPSTREAM / "abotn_evaluator/point_goal/evaluator.py").is_file():
        raise FileNotFoundError(
            f"ABotN-Bench unavailable at {UPSTREAM}, check AL_WALKER_ROOT or ABOTN_REPO"
        )
    sys.dont_write_bytecode = True
    if str(UPSTREAM) not in sys.path:
        sys.path.insert(0, str(UPSTREAM))


@dataclass(frozen=True)
class Task:
    split: str
    index: int
    scene: str
    task: str
    poi: str
    sha256: str

    @property
    def number(self):
        return f"{self.split}:{self.index:04d}"

    @property
    def directory(self):
        return Path(self.split) / self.scene / self.task

    @property
    def base(self):
        return DATA / SPLITS[self.split]

    def check_resources(self):
        maps = self.base / "occmaps" / self.scene / "map"
        for name in ("occ_map.png", "occ_map_meta.txt", "occ_map_height.tiff"):
            if not (maps / name).is_file():
                raise FileNotFoundError(maps / name)
        if not any((SCENES / self.scene / "gs").glob("*/*.ply")):
            raise FileNotFoundError(f"missing Gaussian scene {SCENES / self.scene}")


def catalog(split: str) -> list[Task]:
    folder = DATA / SPLITS[split] / "annotations"
    tasks = []
    for i, path in enumerate(sorted(folder.glob("*/traj_*.json")), 1):
        scene = path.parent.name
        if not all(re.fullmatch(r"[A-Za-z0-9_-]+", x) for x in (scene, path.stem)):
            raise ValueError(f"invalid scene/task name in {path}")
        raw = path.read_bytes()
        poi = json.loads(raw)["label"]["extend"]["goal_label"] if split == "poi" else ""
        tasks.append(Task(split, i, scene, path.stem, poi, hashlib.sha256(raw).hexdigest()))
    if not tasks:
        raise FileNotFoundError(f"no ABotN tasks in {folder}, check ABOTN_DATASET_ROOT")
    return tasks


def select(split: str, numbers: list[int] | None) -> list[Task]:
    if numbers is not None and (not numbers or min(numbers) < 1 or len(numbers) != len(set(numbers))):
        raise ValueError("episode indices must be unique positive integers")
    selected = []
    for key in SPLITS if split == "all" else [split]:
        tasks = catalog(key)
        if numbers and max(numbers) > len(tasks):
            raise ValueError(f"{key} only contains {len(tasks)} tasks")
        selected.extend(tasks if numbers is None else [tasks[n - 1] for n in sorted(numbers)])
    return selected
