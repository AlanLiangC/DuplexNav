"""Fetch pinned public inputs to project storage, verifying every file before use."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

ROOT = Path(os.getenv("DUPLEX_LOCAL", ".local")).resolve()
REPOS = {
    "stimuli": (
        "models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "0c0e3051f131929182e2c023b9537f8b1c68adfe",
        "models/Qwen3-TTS-12Hz-1.7B-CustomVoice",
    ),
    "vision": (
        "models/Qwen/Qwen3.8-27B",
        "1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0",
        "models/Qwen3.8-27B",
    ),
    "moge": (
        "models/microsoft/moge-2-vitl-normal",
        "645fabb53d03bef4aba84af20855c47b5dc0fe50",
        "models/moge-2-vitl-normal",
    ),
    "asr_zh": (
        "models/Qwen/Qwen3-ASR-1.7B",
        "7278e1e70fe206f11671096ffdd38061171dd6e5",
        "models/Qwen3-ASR-1.7B",
    ),
    "data": (
        "datasets/xvirobotics/xvinavbench_home10",
        "21a8e16771c3b4d897fecf8dbff11ccd3125b016",
        "data/XVI-Home10",
    ),
    "nav": (
        "models/LightOriginsHQ/LightNav-0.5",
        "2f5524f492214654855180ee17fdc7bd86ec6180",
        "models/LightNav-0.5",
    ),
    "asr": (
        "models/nvidia/nemotron-3.5-asr-streaming-0.6b",
        "ea30d66debe3740a08b573244286791d423d6b3e",
        "models/nemotron-3.5-asr-streaming-0.6b",
    ),
    "talker": (
        "models/AmphionLive/AmphionLive-1.0-Talker",
        "b7f7b77eeeef144090e1f2af59a219a538d3e6e2",
        "models/amphionlive-1.0-talker",
    ),
    "brain": (
        "models/AmphionLive/AmphionLive-1.0-9B",
        "16d183e7e8d4d45f6e35b52343efc8d55fc02f2d",
        "models/amphionlive-9b",
    ),
}
CHUNK = 64 * 1024**2
CURL = [
    "curl",
    "-fsSL",
    "--connect-timeout",
    "20",
    "--retry",
    "4",
    "--retry-all-errors",
    "--speed-limit",
    "16384",
    "--speed-time",
    "45",
]


def check(path, info):
    if not path.is_file() or path.stat().st_size != info["size"]:
        return False
    if "lfs" in info:
        h, expected = hashlib.sha256(), info["lfs"]["sha256"]
    else:
        h, expected = hashlib.sha1(f"blob {info['size']}\0".encode()), info["blobId"]
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest() == expected


def fetch(url, part, offset, size, total):
    if part.exists() and part.stat().st_size == size:
        return
    args = [] if size == total else ["--range", f"{offset}-{offset + size - 1}"]
    for attempt in range(4):
        if (
            subprocess.run([*CURL, *args, "-o", str(part), url]).returncode == 0
            and part.stat().st_size == size
        ):
            return
        time.sleep(1 + attempt)
    raise RuntimeError(f"failed downloading {part.name}")


def download(kind, pool):
    repo, revision, directory = REPOS[kind]
    url = f"https://huggingface.co/api/{repo}/revision/{revision}?blobs=true"
    dest = ROOT / directory
    dest.mkdir(parents=True, exist_ok=True)
    offline = os.getenv("DUPLEX_OFFLINE") == "1"
    metadata = dest / ".revision.json"
    info = json.loads(metadata.read_bytes() if offline else subprocess.check_output([*CURL, url]))
    if info["sha"] != revision:
        raise ValueError(f"Unexpected revision in {repo}")
    if not offline:
        metadata.write_text(json.dumps(info, indent=2))
    pending = {}
    for entry in info["siblings"]:
        name = entry["rfilename"]
        if name.startswith("media/") or (kind == "asr" and not name.endswith((".nemo", ".md", "LICENSE"))):
            continue
        path = (dest / name).resolve()
        if not path.is_relative_to(dest.resolve()):
            raise ValueError(name)
        if check(path, entry):
            continue
        if offline:
            raise FileNotFoundError(f"Offline input missing or invalid: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        work = path.parent / ("." + path.name + ".parts")
        work.mkdir(exist_ok=True)
        remote = f"https://huggingface.co/{repo.removeprefix('models/')}/resolve/{revision}/{quote(name)}"
        total = entry["size"]
        parts = range(0, max(total, 1), CHUNK)
        for offset in parts:
            pending[
                pool.submit(fetch, remote, work / str(offset), offset, min(CHUNK, total - offset), total)
            ] = (path, entry, work, parts)
    complete = set()
    for future in as_completed(pending):
        future.result()
        path, entry, work, parts = pending[future]
        complete.add((path, future))
        if sum(p == path for p, _ in complete) != len(parts):
            continue
        tmp = path.with_suffix(path.suffix + ".partial")
        with tmp.open("wb") as out:
            for offset in parts:
                with (work / str(offset)).open("rb") as src:
                    shutil.copyfileobj(src, out, 4 << 20)
        if not check(tmp, entry):
            shutil.rmtree(work)
            raise RuntimeError(f"checksum mismatch for {path}")
        tmp.replace(path)
        shutil.rmtree(work)
        print(f"{kind} verified {path.name} ({entry['size']:,} bytes)", flush=True)
    if kind == "data":
        hashes = Path(__file__).resolve().parents[1] / "configs/locks/data.sha256"
        if (dest / "SHA256SUMS").read_bytes() != hashes.read_bytes():
            raise ValueError("Expected Home10 archive digests differ")
        subprocess.run(["sha256sum", "-c", hashes], cwd=dest, check=True)
    print(f"{kind} ready {revision}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", nargs="+", choices=list(REPOS))
    parser.add_argument("-j", type=int, default=8)
    args = parser.parse_args()
    with ThreadPoolExecutor(args.j) as pool:
        for kind in args.inputs:
            download(kind, pool)
