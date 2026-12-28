"""A per-run, private 3DGS process using the AL_Walker CUDA extensions."""

import io
import json
import math
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager
from multiprocessing import Pipe
from pathlib import Path

from PIL import Image

from adapters.abotn.catalog import EDEN, PYTHON, ROOT, RUNTIME, SCENES, UPSTREAM


@contextmanager
def render_process(gpu, log):
    directory = UPSTREAM / "render_server"
    local = Path(os.getenv("DUPLEX_LOCAL", ROOT / ".local"))
    env = {
        **os.environ,
        "CUDA_VISIBLE_DEVICES": str(gpu),
        "DUPLEX_JOB_ROOT": str(ROOT),
        "PYTHONPATH": os.pathsep.join(
            map(str, [RUNTIME / "render-site", directory, EDEN / "site-packages"])
        ),
        "PYTHONDONTWRITEBYTECODE": "1",
        "MPLCONFIGDIR": str(local / "cache/matplotlib"),
        "HOME": str(local / "model-home"),
    }
    (local / "tmp").mkdir(exist_ok=True, parents=True)
    (local / "model-home").mkdir(exist_ok=True)
    parent, child = Pipe()
    with parent, child, tempfile.TemporaryDirectory(dir=local / "tmp") as cwd, log.open("ab") as output:
        args = [
            PYTHON,
            "-u",
            Path(__file__).with_name("render_worker.py"),
            str(child.fileno()),
            directory / "render_sim_dynamic.py",
            "--gpus",
            str(gpu),
            "--scenes_root",
            SCENES,
            "--max_scenes_per_gpu",
            "1",
        ]
        proc = subprocess.Popen(
            args, cwd=cwd, env=env, pass_fds=(child.fileno(),), stdout=output, stderr=subprocess.STDOUT
        )
        child.close()
        try:
            if not parent.poll(180) or parent.recv_bytes(128) != b"ready":
                raise RuntimeError(f"ABotN renderer failed to start, see {log}")
            yield parent
        except (EOFError, ConnectionError) as exc:
            raise RuntimeError(f"ABotN renderer disconnected, see {log}") from exc
        finally:
            parent.close()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def renderer(pipe, scale):
    from abotn_evaluator.render_client import GaussianRenderer

    class LocalRenderer(GaussianRenderer):
        def __init__(self):
            super().__init__(render_url="pipe://render_gs", num_views=3)
            self.trajectory = []
            self.last_image = None

        def render_at_pose(self, pose, scene_id, **kwargs):
            started = time.monotonic()
            images = super().render_at_pose(pose, scene_id, **kwargs)
            # Renderer order is left/right/front. ShortMemory performs the reorder for the agent.
            self.last_image = images[self.view_names.index("front")]
            self.trajectory.append(
                dict(
                    step=len(self.trajectory),
                    x=pose[0, 3],
                    y=pose[1, 3],
                    z=pose[2, 3],
                    yaw_rad=math.atan2(pose[1, 0], pose[0, 0]),
                    r00=pose[0, 0],
                    r01=pose[0, 1],
                    r10=pose[1, 0],
                    r11=pose[1, 1],
                    render_ms=round(1000 * (time.monotonic() - started), 3),
                )
            )
            return images

        def _render_request(self, cam_extrinsics, scene_id, need_depth=False):
            payload = dict(
                scene_id=scene_id,
                cam_extrinsics=cam_extrinsics,
                cam_intrinsics=self.camera_config.intrinsics_colmap,
                render_scale=scale,
                return_depth_img=False,
                return_depth_npz=False,
            )
            pipe.send_bytes(json.dumps(payload).encode())
            if not pipe.poll(180):
                raise TimeoutError(f"3DGS render timed out for {scene_id}")
            with Image.open(io.BytesIO(pipe.recv_bytes(16 << 20))) as img:
                return img.convert("RGB")

    return LocalRenderer()
