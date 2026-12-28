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

from adapters.go2.control import BUTTON_TTL, LINK_TTL, MCF_FREEWALK, STATE_TTL, LocalControl, Safety
from adapters.go2.lidar import validate


def latest_state(msg):
    pose = [float(msg.position[0]), float(msg.position[1]), float(msg.imu_state.rpy[2])]
    speed = [float(msg.velocity[0]), float(msg.velocity[1]), float(msg.yaw_speed)]
    if not all(map(math.isfinite, pose + speed)):
        return None
    return dict(t=time.monotonic(), pose=pose, speed=speed, mode=int(msg.mode), error=int(msg.error_code))


class RemotePreview:
    """LowState can repeat the last radio payload. Never use it to authorize motion."""

    def __init__(self):
        self.sample = None
        self.tick = None

    def observe(self, msg):
        data = bytes(msg.wireless_remote)
        tick = int(msg.tick)
        if self.tick is not None and not 0 < (tick - self.tick) % (1 << 32) < (1 << 31):
            return
        self.tick = tick
        if len(data) != 40 or data[:2] != b"\x55\x51":
            self.sample = None
            return
        self.sample = (time.monotonic(), int.from_bytes(data[2:4], "little"))

    def keys(self):
        sample = self.sample
        if sample and 0 <= time.monotonic() - sample[0] < BUTTON_TTL:
            return sample[1]
        return None


def motion_client():
    from unitree_sdk2py.go2.sport.sport_client import SportClient

    client = SportClient()
    client.SetTimeout(0.15)
    client.Init()
    return client


def mode_client(timeout):
    from unitree_sdk2py.comm.motion_switcher.motion_switcher_client import MotionSwitcherClient

    client = MotionSwitcherClient()
    client.SetTimeout(timeout)
    client.Init()
    return client


def confirm_mcf(client, clock=time.monotonic):
    """Timestamp the request, not the reply. Never select or release a controller."""
    start = clock()
    try:
        code, info = client.CheckMode()
    except Exception:
        return -math.inf
    if (
        code == 0
        and isinstance(info, dict)
        and info.get("form") == "0"
        and info.get("name") == "mcf"
        and 0 <= clock() - start < LINK_TTL
    ):
        return start
    return -math.inf


def avoidance_client():
    from unitree_sdk2py.go2.obstacles_avoid.obstacles_avoid_client import ObstaclesAvoidClient

    client = ObstaclesAvoidClient()
    client.SetTimeout(0.15)
    client.Init()
    return client


def check_avoidance(ctrl, client, *, enable=False):
    """Only an explicit request while stationary can turn avoidance on. Never turn it off."""
    start = ctrl.clock()
    try:
        code, on = client.SwitchGet()
        if code == 0 and on is False and enable:
            with ctrl.lock:
                ctrl.avoidance = (None, -math.inf)
                s = ctrl.state
                stationary = (
                    not ctrl.active and not ctrl.armed and not ctrl.trip and not ctrl.ack
                    and s and 0 <= ctrl.clock() - s["t"] < STATE_TTL
                    and all(abs(v) < 0.05 for v in s["speed"])
                )
            if stationary and client.SwitchSet(True) == 0:
                start = ctrl.clock()
                code, on = client.SwitchGet()
        if code == 0 and 0 <= ctrl.clock() - start < LINK_TTL:
            if on is True:
                ctrl.avoidance = (True, start)
                return "on"
            if on is False:
                ctrl.avoidance = (False, start)
                return "off"
    except Exception:
        pass
    ctrl.avoidance = (None, -math.inf)
    return "unavailable"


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
        from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_

        limits = Safety.from_config(config) if drive else None
        ChannelFactoryInitialize(0, interface)
        self.video = VideoClient()
        self.video.SetTimeout(0.8)
        self.video.Init()
        self.ctrl = LocalControl(limits, motion_client() if drive else None)
        self.preview = None if drive else RemotePreview()
        self.cloud_process = None
        self.monitor_stop = threading.Event()
        self.monitor_thread = None
        self.closing = False
        self.subs = []
        self.last_stamp = -1

        def motion(msg):
            stamp = msg.stamp.sec * 1_000_000_000 + msg.stamp.nanosec
            if stamp > self.last_stamp:
                self.last_stamp = stamp
                self.ctrl.state = latest_state(msg)

        def subscribe(name, kind, callback):
            sub = ChannelSubscriber(name, kind)
            sub.Init(callback)
            self.subs.append(sub)

        for name in ("rt/sportmodestate", "rt/lf/sportmodestate"):
            subscribe(name, SportModeState_, motion)

        def remote(msg):
            self.ctrl.remote = (time.monotonic(), int(msg.keys))

        # Radio and point cloud are dashboard telemetry only.
        try:
            from unitree_sdk2py.idl.unitree_go.msg.dds_ import WirelessController_

            subscribe("rt/wirelesscontroller", WirelessController_, remote)
        except Exception as exc:
            print("Optional wireless telemetry unavailable:", exc, file=sys.stderr)
        if self.preview is not None:
            try:
                from unitree_sdk2py.idl.unitree_go.msg.dds_ import LowState_

                subscribe("rt/lf/lowstate", LowState_, self.preview.observe)
            except Exception as exc:
                print("Optional LowState preview unavailable:", exc, file=sys.stderr)
        if topic:
            args = [ros_python, "-m", "adapters.go2.lidar", topic]
            if config and config.get("lidar"):
                try:
                    args += ["--calibration", json.dumps(validate(config["lidar"]))]
                except (AttributeError, KeyError, TypeError, ValueError):
                    print("Incomplete LiDAR display settings. Showing raw ranges.", file=sys.stderr)
            try:
                self.cloud_process = subprocess.Popen(
                    args, stdout=subprocess.PIPE, text=True, env=ros_environment()
                )
            except OSError as exc:
                print("Optional PointCloud2 reader unavailable:", exc, file=sys.stderr)
            else:
                threading.Thread(target=self._read_ranges, daemon=True).start()
        if limits and limits.supports_mcf:
            self.monitor_thread = threading.Thread(target=self._watch_mcf, daemon=True)
            self.monitor_thread.start()

    def _watch_mcf(self):
        # Standard firmware needs no mode-switching client. Only query ambiguous
        # MCF state fields, off the control timer. Never switch the robot's mode.
        client = None
        while not self.monitor_stop.is_set():
            state = self.ctrl.state
            if state and state["mode"] == 0 and state["error"] == MCF_FREEWALK:
                if client is None:
                    try:
                        client = mode_client(0.15)
                    except Exception as exc:
                        print("MCF query unavailable:", exc, file=sys.stderr)
                        return
                self.ctrl.record_mcf(confirm_mcf(client))
            else:
                self.ctrl.record_mcf(-math.inf)
            if self.monitor_stop.wait(0.20):
                return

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
        self.monitor_stop.set()
        self.ctrl.stop()
        if self.monitor_thread:
            self.monitor_thread.join(timeout=1)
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
