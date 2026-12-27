"""Pinned public sources. Never reset an existing checkout or rewrite a model tree."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from fetch import CURL, ROOT

LOCKS = Path(__file__).resolve().parents[1] / "configs/locks"
SOURCES = {
    "xvinavbench": "xvirobotics/xvinavbench",
    "IsaacLab": "isaac-sim/IsaacLab",
    "LightNav-0.5": "lightorigins/LightNav-0.5",
    "AmphionLive": "AmphionTeam/AmphionLive",
    "AmphionLive/model_serving/third_party/dots.tts": "rednote-hilab/dots.tts",
}
ARCHIVES = {
    "Speech-097dfe9e2f": (
        "NVIDIA-NeMo/Speech",
        "nemo",
        "097dfe9e2f",
        "d00a37a0aab33020a5f304569e914ecea8ec3019512199369e925f3e56357a46",
    ),
    "MoGe": (
        "microsoft/MoGe",
        "MoGe",
        "7ff472ddecc2f05fa2efc5396337b3e0de5f7247",
        "d3679194a3ed08e42d0b56dc4e5d4663c2c13dca403255454dd127003aa66d2d",
    ),
    "utils3d-moge": (
        "EasternJournalist/utils3d-moge",
        "utils3d-moge",
        "62f09d58509485564e24d5d9f6aac9ee9ebc0c37",
        "a6917f2e641b1221daf2e2df06f4605e1754defa07abf4059fc514ddbebffc68",
    ),
}
WHEELS = {
    "client": "7454bec1b6c87b389fe37ed57154674eb73ec00c40655b0717de9af8a62b0942",
    "server": "0315e7b5ec966dc7d02d26dc25fa53ac81d8a820a8c36affeffd88aef53ca172",
}


def verify(path, expected):
    with path.open("rb") as src:
        actual = hashlib.file_digest(src, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"Checksum mismatch: {path} ({actual})")


def git_checkout(path, repo, rev):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            dest = Path(temp) / "checkout"

            def run(*args):
                subprocess.run(["git", "-C", str(dest), *args], check=True)

            dest.mkdir()
            run("init", "-q")
            run("remote", "add", "origin", f"https://github.com/{repo}.git")
            run("fetch", "--depth", "1", "origin", rev)
            run("checkout", "--quiet", "--detach", "FETCH_HEAD")
            dest.rename(path)
    actual = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    if actual != rev:
        raise SystemExit(f"{path}: expected {rev}, found {actual}. Use a separate DUPLEX_LOCAL.")
    subprocess.run(["git", "-C", str(path), "diff", "--exit-code", "--quiet", "HEAD", "--"], check=True)


def archive(path, repo, key, rev, expected):
    marker = path / ".source-revision"
    if marker.is_file() and marker.read_text().strip() == rev:
        return
    file = ROOT / "tmp" / (key + ".tar.gz")
    if not file.is_file():
        temp = file.with_suffix(".download")
        subprocess.run([*CURL, f"https://codeload.github.com/{repo}/tar.gz/{rev}", "-o", temp], check=True)
        verify(temp, expected)
        temp.replace(file)
    verify(file, expected)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        work = Path(temp) / "source"
        work.mkdir()
        subprocess.run(["tar", "-xzf", file, "-C", work, "--strip-components=1"], check=True)
        if path.exists():
            # An earlier extraction may lack the marker. Only adopt an exact match.
            subprocess.run(
                [
                    "diff",
                    "-qr",
                    "--exclude=__pycache__",
                    "--exclude=*.egg-info",
                    "--exclude=build",
                    "--exclude=*.pyc",
                    work,
                    path,
                ],
                check=True,
            )
        else:
            work.rename(path)
    marker.write_text(rev + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    versions = json.loads((LOCKS / "upstream.json").read_text())["upstream"]
    for name in args.names or [*SOURCES, *ARCHIVES]:
        path = ROOT / "src" / name
        if name in SOURCES:
            git_checkout(path, SOURCES[name], versions[name])
        else:
            archive(path, *ARCHIVES[name])
        if name == "xvinavbench":
            for wheel, digest in WHEELS.items():
                verify(path / "dist" / f"xvinavbench_{wheel}-0.1.1-py3-none-any.whl", digest)
        print(name, "verified")


if __name__ == "__main__":
    main()
