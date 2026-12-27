"""Capture the local version matrix without copying any models or credentials."""

from __future__ import annotations

import hashlib
import os
import subprocess
from importlib.metadata import version
from pathlib import Path

from fetch import REPOS, ROOT
from local400 import setup

from memory.journal import save


def sha(p: Path):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def capture():
    versions = {}
    for name in (
        "xvinavbench",
        "LightNav-0.5",
        "AmphionLive",
        "IsaacLab",
        "AmphionLive/model_serving/third_party/dots.tts",
    ):
        path = ROOT / "src" / name
        if path.is_dir():
            versions[name] = run("git", "-C", str(path), "rev-parse", "HEAD")
    for name in ("MoGe", "utils3d-moge", "Speech-097dfe9e2f"):
        path = ROOT / "src" / name
        marker = path / ".source-revision"
        if marker.is_file():
            versions[name] = marker.read_text().strip()
    matrix = dict(
        upstream=versions,
        runtime=dict(version=setup.VERSION, source=setup.SOURCE, revision=setup.REVISION),
        python={k: version(k) for k in ("xvinavbench-client", "xvinavbench-server")},
        inputs={key: dict(repo=repo, revision=rev) for key, (repo, rev, _) in REPOS.items()},
        isaac_sim=(Path(os.environ.get("ISAAC_SIM_PATH", ROOT / "isaac-sim")) / "VERSION")
        .read_text()
        .strip(),
        embodiment="checkpoint_default",
        camera="fisheye",
        engine="vllm_local",
    )
    for key in ["infer", "voice", "recognizer", "stimuli", "geometry"]:
        python = ROOT / "envs" / key / "bin/python"
        if python.exists():
            names = (
                ["torch", "torchvision", "opencv-python-headless"]
                if key == "geometry"
                else ["torch", "transformers", "vllm"]
                if key == "infer"
                else ["torch", "transformers", "torchaudio"]
                + {"recognizer": ["qwen-asr", "silero-vad", "onnxruntime"], "stimuli": ["qwen-tts"]}.get(
                    key, []
                )
            )
            matrix[key] = {
                name: run(
                    str(python), "-c", f"from importlib.metadata import version;print(version({name!r}))"
                )
                for name in names
            }
    vision = Path(os.getenv("VISION_WEIGHTS", "/inspire/hdd/global_public/public_models/Qwen/Qwen3.8-27B"))
    if (vision / "config.json").exists():
        meta = vision / ".cache/huggingface/download"
        revisions = {p.read_text().splitlines()[0] for p in meta.glob("model-*.safetensors.metadata")}
        if (vision / ".revision.json").is_file():
            import json

            revisions.add(json.loads((vision / ".revision.json").read_text())["sha"])
        matrix["inputs"]["vision"] = dict(
            repo=REPOS["vision"][0],
            revision=next(iter(revisions)) if len(revisions) == 1 else None,
            config_sha256=sha(vision / "config.json"),
            index_sha256=sha(vision / "model.safetensors.index.json"),
        )
    save(ROOT / "services.json", matrix)
    return matrix


if __name__ == "__main__":
    print(capture())
