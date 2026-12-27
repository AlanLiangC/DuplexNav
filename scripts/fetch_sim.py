"""Download and integrity-test the 5.1 standalone bundle, keeping all I/O local."""

import hashlib
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from fetch import CHUNK, ROOT, fetch

url = "https://downloads.isaacsim.nvidia.com/isaac-sim-standalone-5.1.0-linux-x86_64.zip"
size = 8768419777
SHA256 = "6ab0109278c4868b6d796d5e435a0116874cd50a392edfa7cc3350debfb7a187"


def main():
    if os.environ.get("ACCEPT_EULA") != "Y" or os.environ.get("OMNI_KIT_ACCEPT_EULA") != "YES":
        raise SystemExit("Review and accept the NVIDIA license before setup. See README.")
    archive = ROOT / url.split("/")[-1]
    dest = Path(os.environ.get("ISAAC_SIM_PATH", ROOT / "isaac-sim"))
    if not archive.exists():
        chunks = ROOT / "tmp" / "isaac"
        chunks.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(8) as pool:
            jobs = [
                pool.submit(fetch, url, chunks / str(pos), pos, min(CHUNK, size - pos), size)
                for pos in range(0, size, CHUNK)
            ]
            for idx, job in enumerate(as_completed(jobs), 1):
                job.result()
                print(f"{idx}/{len(jobs)}", flush=True)
        part = archive.with_suffix(".tmp")
        with part.open("wb") as out:
            for pos in range(0, size, CHUNK):
                with (chunks / str(pos)).open("rb") as f:
                    shutil.copyfileobj(f, out, 4 << 20)
        assert part.stat().st_size == size
        part.rename(archive)
        shutil.rmtree(chunks)
    with archive.open("rb") as f:
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
    print("SHA256", checksum, flush=True)
    if checksum != SHA256:
        raise RuntimeError(f"unexpected Isaac Sim archive digest at {archive}")
    subprocess.run(["unzip", "-oq", str(archive), "-d", str(dest)], check=True)
    assert (dest / "python.sh").is_file()
    examples = dest / "extension_examples"
    if not examples.exists() and not examples.is_symlink():
        examples.symlink_to("exts/isaacsim.examples.interactive/isaacsim/examples/interactive")
    print("Ready", dest)


if __name__ == "__main__":
    main()
