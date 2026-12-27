"""Install the pinned Linux x64 FFmpeg tools in the project only."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fetch import CURL, ROOT

REVISION = "df95abcb0ce6efff710dda5ef28a2f6f1dc21493"
URL = f"https://media.githubusercontent.com/media/zackees/ffmpeg_bins/{REVISION}/v8.0/linux.zip"
DIGEST = "ca75b05e887c7a97676632f673031875847be83daa9794298fed9cef8cac14ad"


def check(path):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != DIGEST:
            raise ValueError("unexpected media tools checksum")


def main():
    archive = ROOT / "tmp/ffmpeg.zip"
    output = ROOT / "bin"
    archive.parent.mkdir(exist_ok=True, parents=True)
    output.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=archive.parent) as temp:
        from pathlib import Path

        archive_tmp = Path(temp) / "tools.zip"
        if not archive.exists():
            if os.getenv("DUPLEX_OFFLINE") == "1":
                raise FileNotFoundError(archive)
            subprocess.run([*CURL, URL, "-o", archive_tmp], check=True)
            check(archive_tmp)
            archive_tmp.replace(archive)
        else:
            check(archive)
        with ZipFile(archive) as file:
            for program in ("ffmpeg", "ffprobe"):
                dest = output / program
                if dest.exists():
                    if not os.access(dest, os.X_OK):
                        raise ValueError(f"unusable media tool: {dest}")
                    continue
                staged = Path(temp) / program
                with file.open("linux/" + program) as f, staged.open("wb") as target:
                    shutil.copyfileobj(f, target, 1024 * 1024)
                staged.chmod(0o755)
                staged.replace(dest)


if __name__ == "__main__":
    main()
