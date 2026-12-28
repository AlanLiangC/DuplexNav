"""Native Go2 EDU channels, imported only on the Orin. No SDK simulation fallback."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from adapters.go2.control import LocalControl, Safety
from adapters.go2.lidar import validate


def latest_state(msg):
    pose = [float(msg.position[0]), float(msg.position[1]), float(msg.imu_state.rpy[2])]
    speed = [float(msg.velocity[0]), float(msg.velocity[1]), float(msg.yaw_speed)]
    if not all(map(math.isfinite, pose + speed)):
        return None
    return dict(t=time.monotonic(), pose=pose, speed=speed, mode=int(msg.mode), error=int(msg.error_code))


def motion_client():
    from unitree_sdk2py.go2.sport.sport_client import SportClient

    client = SportClient()
    client.SetTimeout(0.15)
    client.Init()
    return client


def ros_environment():
    """Keep the collector's private SDK packages out of Foxy's Python and DDS paths."""
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    for key in ("PYTHONPATH", "CYCLONEDDS_HOME"):
        original = env.pop("DUPLEX_ROS_" + key, None)
        if original is not None:
            if original:
                env[key] = original
            else:
                env.pop(key, None)
    return env


class Native:
    def __init__(self, interface, topic, config=None, drive=False, *, ros_python="/usr/bin/python3"):
        from unitree_sdk2py.core.channel import ChannelFactoryInitialize, ChannelSubscriber
        from unitree_sdk2py.go2.video.video_client import VideoClient
        from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_, WirelessController_

        calibration = validate(config["lidar"]) if config else None
        if drive and (not calibration or not topic or config.get("stopping_tested") is not True):
            raise ValueError("local commissioning required")
        limits = Safety(**config["safety"]) if drive else None
        ChannelFactoryInitialize(0, interface)
        self.video = VideoClient()
        self.video.SetTimeout(0.8)
        self.video.Init()
        self.ctrl = LocalControl(limits, motion_client() if drive else None)
        self.cloud_process = None
        self.closing = False
        self.subs = []
        self.last_stamp = -1

        def motion(msg):
            stamp = msg.stamp.sec * 1_000_000_000 + msg.stamp.nanosec
            if stamp > self.last_stamp:
                self.last_stamp = stamp
                self.ctrl.state = latest_state(msg)

        def remote(msg):
            keys = int(msg.keys)
            neutral = all(math.isfinite(x) and abs(x) < 0.09 for x in (msg.lx, msg.ly, msg.rx, msg.ry))
            held = bool(limits and keys == limits.deadman_mask and neutral)
            self.ctrl.remote = (time.monotonic(), held, keys)

        for name, kind, callback in [
            ("rt/sportmodestate", SportModeState_, motion),
            ("rt/lf/sportmodestate", SportModeState_, motion),
            ("rt/wirelesscontroller", WirelessController_, remote),
        ]:
            sub = ChannelSubscriber(name, kind)
            sub.Init(callback)
            self.subs.append(sub)
        if topic:
            args = [ros_python, "-m", "adapters.go2.lidar", topic]
            if calibration:
                args += ["--calibration", json.dumps(calibration)]
            self.cloud_process = subprocess.Popen(
                args, stdout=subprocess.PIPE, text=True, env=ros_environment()
            )
            threading.Thread(target=self._read_ranges, daemon=True).start()

    def _read_ranges(self):
        for line in self.cloud_process.stdout:
            try:
                self.ctrl.scan = json.loads(line)
            except ValueError:
                self.ctrl.scan = None
        self.ctrl.scan = None
        if not self.closing:
            print("PointCloud2 reader stopped. Check ROS 2 setup and topic.", file=sys.stderr)

    def image(self):
        import cv2
        import numpy as np

        code, data = self.video.GetImageSample()
        if code != 0 or data is None or len(data) == 0:
            raise RuntimeError("SDK2 GetImageSample failed: " + str(code))
        image = cv2.imdecode(np.frombuffer(bytes(data), np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("invalid video sample")
        h, w = image.shape[:2]
        if w > 800:
            image = cv2.resize(image, (800, round(800 * h / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if not ok or buf.size > 166 * 1024:
            raise ValueError("image encoding or size")
        return buf.tobytes()

    def close(self):
        self.closing = True
        self.ctrl.stop()
        if self.cloud_process:
            self.cloud_process.terminate()
            try:
                self.cloud_process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.cloud_process.kill()
                self.cloud_process.wait()
        for sub in self.subs:
            sub.Close()


class Replay:
    def __init__(self, folder):
        self.ctrl = LocalControl()
        self.files = sorted(Path(folder).glob("*.jpg"))
        if not self.files:
            raise ValueError("no replay JPEGs")
        self.index = 0

    def image(self):
        file = self.files[self.index % len(self.files)]
        self.index += 1
        return file.read_bytes()

    def close(self):
        pass
