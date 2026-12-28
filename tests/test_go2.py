"""Go2 boundary tests. No hardware imports, network connection or motor publisher."""

import ast
import asyncio
import base64
import io
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from adapters.go2 import agent, sensors
from adapters.go2.control import LocalControl, Safety, Velocity, follow
from adapters.go2.lidar import cloud, validate
from adapters.go2.policy import FieldPolicy
from adapters.go2.sensors import RemotePreview, confirm_mcf, ros_environment
from evaluation import runner
from gateway.app import create_app
from gateway.go2 import PROTOCOL, Action, Hello, Hub, Sample
from nav.lightnav import Prediction

LIMITS = Safety(speed_m_s=0.1, yaw_rad_s=0.2, controller="standard", mode=3)
POSE = [0.0, 0.0, 0.0]
POINTS = [[0.1 * i, 0.0, 0.0] for i in range(1, 11)]
HELLO = dict(protocol=PROTOCOL, mode="shadow", interface="test", camera="pinhole")
CLIENT = {"origin": "http://testserver", "x-duplex-tab": "browser-123456"}
USER = ("uid", "browser-123456")


def jpeg():
    data = io.BytesIO()
    Image.new("RGB", (128, 96), "navy").save(data, format="JPEG")
    return base64.b64encode(data.getvalue()).decode()


class Clock:
    now = 10.0

    def __call__(self):
        return self.now


def test_lowstate_remote_preview_freshness(monkeypatch):
    clock = Clock()
    monkeypatch.setattr("adapters.go2.sensors.time", SimpleNamespace(monotonic=clock))
    preview = RemotePreview()
    payload = b"\x55\x51\x02\x01" + bytes(36)
    sample = SimpleNamespace(tick=15, wireless_remote=payload)
    preview.observe(sample)
    assert preview.keys() == 258
    clock.now += 0.3
    preview.observe(sample)
    assert preview.keys() is None
    preview.observe(SimpleNamespace(tick=16, wireless_remote=payload[:2] + bytes(38)))
    assert preview.keys() == 0
    preview.observe(SimpleNamespace(tick=17, wireless_remote=bytes(40)))
    assert preview.keys() is None


def test_lidar_diagnostic_clock_independent_of_wall_time():
    start = 1_000_000_000
    end = start + 15_000_000
    remote = 1_790_000_000_000_000_000
    scan = dict(received_ns=end + 100_000_000, stamp_ns=remote + 30_000_000, valid=False, source_age_s=180)
    reply = (start + 1_000_000, remote)
    assert agent.cloud_age_bounds(scan, start, end, [reply]) == (70, 84)
    assert agent.cloud_age_bounds(scan, start, end, [(start - 1, remote)]) is None
    assert agent.cloud_age_bounds(scan, start, end, [reply, reply]) is None
    assert agent.cloud_age_bounds(scan, start, end, []) is None
    for received in (end - 1, end + 360_000_000):
        assert agent.cloud_age_bounds(dict(scan, received_ns=received), start, end, [reply]) is None
    assert not scan["valid"] and scan["source_age_s"] == 180


@pytest.mark.parametrize("mode, expected", [("shadow", 258), ("live", None), ("replay", None)])
def test_lowstate_keys_only_in_shadow_packet(mode, expected):
    ctrl = LocalControl()
    source = SimpleNamespace(ctrl=ctrl, image=lambda: b"jpg", preview=SimpleNamespace(keys=lambda: 258))
    hello = dict(HELLO, mode=mode)
    replies = iter([dict(hello, id="test"), dict(revision=0, seq=1, run=False)])
    sent = []
    link = SimpleNamespace(send=sent.append, recv=lambda timeout: json.dumps(next(replies)))
    agent.stream(source, link, hello, limit=1)
    assert json.loads(sent[1])["telemetry"]["keys"] == expected
    assert ctrl.remote is None and ctrl.telemetry()["keys"] is None


class FakeMotor:
    def __init__(self):
        self.sent = []
        self.failed = False

    def StopMove(self):
        self.sent.append("stop")
        return 0

    def Move(self, *v):
        self.sent.append(v)
        return int(self.failed)


def fresh(ctrl):
    ctrl.state = dict(t=ctrl.clock(), pose=POSE, speed=POSE, error=0, mode=LIMITS.mode)


def proposal(seq=1, revision=0, points=POINTS):
    return dict(seq=seq, revision=revision, run=True, plan=dict(source=seq, points=points))


def moving():
    c = LocalControl(LIMITS, FakeMotor(), clock=Clock())
    fresh(c)
    c.remember(1, c.clock(), POSE)
    c.receive(proposal(), 1)
    assert c.motor.sent == []
    c.tick()
    assert c.motor.sent == ["stop"]
    c.clock.now += 0.04
    c.tick()
    assert c.motor.sent[-1] == (0.1, 0, 0) and c.receipt == "sent"
    return c


def test_shadow_prints_each_new_plan_once_without_motor(capsys):
    ctrl = LocalControl()
    fresh(ctrl)
    source = SimpleNamespace(ctrl=ctrl, image=lambda: b"jpg")
    plan = proposal(revision=0)
    replies = iter([dict(HELLO, id="test"), plan, dict(plan, seq=2)])
    link = SimpleNamespace(send=lambda _: None, recv=lambda timeout: json.dumps(next(replies)))
    agent.stream(source, link, HELLO, limit=2, preview_limits=Safety(speed_m_s=0.06))
    out = capsys.readouterr().out
    assert out.count("源帧 #1 · preview") == 1
    assert "前进" in out and "vx=0.060 m/s" in out
    assert ctrl.motor is None and ctrl.gate is None and ctrl.telemetry()["output"] == [0, 0]


def test_preview_cancel_during_capture_drops_pending_image():
    cancel = threading.Event()
    sent = []

    def image():
        cancel.set()
        return b"jpg"

    source = SimpleNamespace(ctrl=LocalControl(), image=image)
    link = SimpleNamespace(send=sent.append, recv=lambda timeout: json.dumps(dict(HELLO, id="test")))
    agent.stream(source, link, HELLO, limit=1, preview_limits=LIMITS, cancel=cancel)
    assert list(map(json.loads, sent)) == [HELLO]


def test_shadow_preview_rejects_stale_and_invalid_inputs():
    c = LocalControl(clock=Clock())
    fresh(c)
    c.remember(1, c.clock(), POSE)
    plan = proposal(revision=0, points=[[0, 0, 0.8]] * 10)
    c.receive(plan, 1)
    assert "原地左转" in agent.preview_line(c, plan["plan"], LIMITS)
    assert "轨迹点数异常" in agent.preview_line(c, dict(source=1, points=[]), LIMITS)
    c.clock.now += 0.3
    assert "缺少新鲜位姿" in agent.preview_line(c, plan["plan"], LIMITS)
    c.clock.now += 0.6
    assert "源帧过期" in agent.preview_line(c, plan["plan"], LIMITS)
    assert c.receipt == "preview" and not c.active and c.motor is None


def test_shadow_has_no_publisher_and_rejects_expired_frames():
    c = LocalControl(clock=Clock())
    c.remember(1, c.clock(), None)
    c.receive(proposal(), 1)
    c.tick()
    assert c.receipt == "preview" and c.gate is None and c.motor is None
    c.remember(2, c.clock(), None)
    c.clock.now += 1
    c.receive(proposal(2), 2)
    assert c.receipt == "expired" and not c.active
    assert c.telemetry()["block"] == "readonly"
    with pytest.raises(ValueError):
        LocalControl(None, FakeMotor())


@pytest.mark.parametrize("mode", [0, 1, 3])
def test_live_without_config_lidar_or_handset(mode):
    c = LocalControl(Safety.from_config(None), FakeMotor(), clock=Clock())
    fresh(c)
    c.state["mode"] = mode
    c.remember(1, c.clock(), POSE)
    assert c.telemetry()["keys"] is None and not c.telemetry()["ranges"] and not c.block()
    c.receive(proposal(), 1)
    c.tick()
    c.clock.now += 0.04
    c.tick()
    assert c.motor.sent == ["stop", (0.30, 0.0, 0.0)]
    for keys in (8, 0, None):
        c.remote = (c.clock(), keys) if keys is not None else None
        c.scan = dict(t=c.clock(), valid=keys == 8, ranges=[0.05] + [None] * 35, frame="raw")
        c.clock.now += 0.04
        c.tick()
        assert c.telemetry()["keys"] == keys and not c.block()
        assert c.motor.sent[-1] == (0.30, 0.0, 0.0) and c.armed
    c.stop()
    assert c.motor.sent[-1] == "stop"


@pytest.mark.parametrize("legacy", [False, True])
def test_drive_cli_uses_sdk_without_optional_inputs(tmp_path, monkeypatch, legacy):
    motor = FakeMotor()
    topics = {}
    video = SimpleNamespace(Init=lambda: None, SetTimeout=lambda _: None)
    channel = SimpleNamespace(
        ChannelFactoryInitialize=lambda domain, nic: None,
        ChannelSubscriber=lambda name, kind: SimpleNamespace(
            Init=lambda fn: topics.update({name: fn}), Close=lambda: topics.pop(name)
        ),
    )
    for module, stub in {
        "core.channel": channel,
        "go2.video.video_client": SimpleNamespace(VideoClient=lambda: video),
        "idl.unitree_go.msg.dds_": SimpleNamespace(SportModeState_=object),
    }.items():
        monkeypatch.setitem(sys.modules, "unitree_sdk2py." + module, stub)
    monkeypatch.setattr(sensors, "motion_client", lambda: motor)
    monkeypatch.setattr(agent.signal, "signal", lambda *args: None)
    monkeypatch.setattr(agent.socket, "if_nameindex", lambda: [(1, "test")])
    monkeypatch.setattr(agent.getpass, "getpass", lambda _: "x" * 24)
    monkeypatch.setattr(agent, "open_link", lambda *args: io.StringIO())
    argv = ["agent", "--interface", "test", "--drive"]
    if legacy:
        settings = tmp_path / "safety.json"
        settings.write_text(
            json.dumps(
                dict(
                    stopping_tested=False,
                    lidar={"frame": "", "height_band_m": [None, None]},
                    safety=dict(mode=None, deadman_mask=None, clearance_m=0.9, speed_m_s=0.06),
                )
            )
        )
        argv.extend(["--config", str(settings), "--ros-python", str(tmp_path / "absent")])
    else:
        argv.extend(["--cloud", ""])
    monkeypatch.setattr(sys, "argv", argv)

    def exercise(source, link, hello):
        assert hello["mode"] == "live" and source.cloud_process is None
        assert set(topics) == {"rt/sportmodestate", "rt/lf/sportmodestate"}
        topics["rt/sportmodestate"](
            SimpleNamespace(
                stamp=SimpleNamespace(sec=1, nanosec=0),
                position=POSE,
                velocity=POSE,
                imu_state=SimpleNamespace(rpy=POSE),
                yaw_speed=0,
                mode=3,
                error_code=0,
            )
        )
        c = source.ctrl
        c.remember(1, c.clock(), POSE)
        c.receive(proposal(), 1)
        c.tick()
        c.tick()

    monkeypatch.setattr(agent, "stream", exercise)
    agent.main()
    assert not topics
    assert motor.sent == ["stop", (0.06 if legacy else 0.30, 0.0, 0.0), "stop"]


def test_check_needs_only_camera_and_state(monkeypatch):
    monkeypatch.setattr(agent, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(agent, "report_controller", lambda *args: None)
    c = LocalControl(clock=Clock())
    source = SimpleNamespace(ctrl=c, preview=None, image=lambda: b"jpg")
    fresh(c)
    agent.check(source)
    c.state = None
    with pytest.raises(SystemExit, match="SportModeState"):
        agent.check(source)


def test_mcf_requires_fresh_query():
    clock = Clock()
    for controller, mode in [("mcf", 0), ("mcf", 3), ("mcf", 1005), ("unknown", 100)]:
        with pytest.raises(ValueError):
            Safety(mode=mode, controller=controller)
    standard = LocalControl(LIMITS, FakeMotor(), clock=clock)
    fresh(standard)
    standard.state.update(mode=0, error=100)
    standard.mcf_checked_at = clock()
    assert standard.block() == "posture"
    c = LocalControl(Safety(controller="mcf"), FakeMotor(), clock=clock)
    fresh(c)
    c.state.update(mode=0, error=100)
    c.remember(1, clock(), POSE)
    assert c.block() == "posture"
    for result in [(1, None), (0, {}), (0, {"name": "mcf", "form": "1"}), (0, {"name": "other"})]:
        c.mcf_checked_at = confirm_mcf(SimpleNamespace(CheckMode=lambda value=result: value), clock)
        assert c.block() == "posture"

    def delayed():
        clock.now += 0.5
        return 0, {"form": "0", "name": "mcf"}

    assert confirm_mcf(SimpleNamespace(CheckMode=delayed), clock) == -math.inf

    def unavailable():
        raise TimeoutError()

    assert confirm_mcf(SimpleNamespace(CheckMode=unavailable), clock) == -math.inf
    assert c.motor.sent == []


@pytest.mark.parametrize("controller", ["auto", "mcf"])
@pytest.mark.parametrize(
    "loss", ["controller", "invalid_mode", "changed_code", "zero_code", "expired_query"]
)
def test_mcf_command_and_fail_closed(controller, loss):
    clock = Clock()
    c = LocalControl(Safety(controller=controller), FakeMotor(), clock=clock)
    fresh(c)
    c.state.update(mode=0, error=100)
    query = SimpleNamespace(CheckMode=lambda: (0, {"name": "mcf", "form": "0"}))
    c.record_mcf(confirm_mcf(query, clock))
    c.remember(1, clock(), POSE)
    c.receive(proposal(), 1)
    c.tick()
    clock.now += 0.04
    c.tick()
    assert c.motor.sent == ["stop", (0.30, 0, 0)]
    if loss == "controller":
        c.mcf_checked_at = -math.inf
    elif loss == "invalid_mode":
        c.state["mode"] = 3
    elif loss == "changed_code":
        c.state["error"] = 1005
    elif loss == "zero_code":
        c.state["error"] = 0
    elif loss == "expired_query":
        c.mcf_checked_at -= 0.5
    clock.now += 0.04
    c.tick()
    assert c.trip == "posture" and not c.armed and c.motor.sent[-1] == "stop"


@pytest.mark.parametrize(
    "fault",
    [
        "state",
        "posture",
        "link",
        "expired",
        "camera",
        "trajectory",
        "sdk",
        "timer",
    ],
)
def test_live_trip_latched_even_after_recovery(fault):
    c = moving()
    c.clock.now += 0.04
    if fault == "state":
        c.state["t"] -= 0.3
    elif fault == "posture":
        c.state["error"] = 1
    elif fault == "link":
        c.last_rx -= 0.4
    elif fault == "expired":
        c.plan = (c.clock() - 0.9, POSE, POINTS)
    elif fault == "camera":
        c.last_camera -= 0.5
    elif fault == "trajectory":
        c.plan = (c.clock(), POSE, [[math.nan, 0, 0]])
    elif fault == "sdk":
        c.motor.failed = True
    elif fault == "timer":
        c.clock.now += 0.16
        fresh(c)
    c.tick()
    assert c.motor.sent[-1] == "stop" and c.trip == fault and not c.armed
    length = len(c.motor.sent)
    fresh(c)
    c.remember(2, c.clock(), POSE)
    c.receive(proposal(2), 2)
    c.tick()
    assert c.trip == fault and len(c.motor.sent) == length


def test_generation_mismatch_and_hold_disarm():
    c = moving()
    c.receive(dict(seq=2, revision=1, run=False), 2)
    assert c.motor.sent[-1] == "stop" and not c.trip and not c.armed
    with pytest.raises(ValueError):
        c.receive(proposal(3), 3)
    assert c.trip == "protocol"


@pytest.mark.parametrize(
    "points,pose,why",
    [
        ([[-0.30, 0, 0]], POSE, "后方"),
        ([[0.1, 0, 0]], [0.09, 0, 0], "末端"),
        (POINTS, [0.23, 0, 0], "位姿"),
        ([[0, 0, 0]], POSE, "有效位移"),
        ([[0, 0, 0.3], [0, 0, 0.6], [-0.3, 0, 0.6]], POSE, "不一致"),
        ([[0, 0, 0.3], [0, 0, 0.6], [0.3, 0.2, 0.6]], [0.06, 0, 0], "位置偏移"),
        ([[float("nan"), 0, 0]], POSE, "数据异常"),
    ],
)
def test_trajectory_stop_explains_refusal_without_rearming(points, pose, why):
    c = moving()
    c.state["pose"] = pose
    c.plan = (c.clock(), POSE, points)
    c.tick()
    assert c.trip == "trajectory" and why in c.trajectory_reason
    assert c.motor.sent[-1] == "stop" and not c.active and not c.armed
    length = len(c.motor.sent)
    c.remember(2, c.clock(), pose)
    c.receive(proposal(2), 2)
    c.tick()
    assert len(c.motor.sent) == length and c.trip == "trajectory"


@pytest.mark.parametrize("fault", ["trajectory", "expired"])
def test_portal_trajectory_stop_keeps_diagnostics_and_rejects_motion(fault):
    ctrl = moving()
    ctrl.plan = (ctrl.clock() - (1 if fault == "expired" else 0), POSE, [[-0.3, 0, 0]])
    ctrl.tick()
    length = len(ctrl.motor.sent)
    hello = dict(HELLO, mode="live")
    replies = iter([dict(hello, id="test"), proposal(1), proposal(2)])
    sent = []
    link = SimpleNamespace(send=sent.append, recv=lambda timeout: json.dumps(next(replies)))
    agent.stream(SimpleNamespace(ctrl=ctrl, image=lambda: b"jpg"), link, hello, portal=True, limit=2)
    assert len(sent) == 3 and len(ctrl.motor.sent) == length
    for raw in sent[1:]:
        telemetry = json.loads(raw)["telemetry"]
        assert telemetry["block"] == fault
        assert ("后方" in telemetry["trip"]) if fault == "trajectory" else telemetry["trip"] == "expired"
        assert telemetry["receipt"] == "halt"


def test_follow_compensates_and_refuses_reverse():
    assert follow([[-0.3, 0, 0]], POSE, POSE, LIMITS) == Velocity()
    assert follow([[0, 0, 0.7]], POSE, POSE, LIMITS) == Velocity(0, 0.2)
    assert follow(POINTS, POSE, [0.03, 0, 0.2], LIMITS).yaw_rad_s < 0
    assert follow(POINTS[:2], POSE, [0.18, 0, 0], LIMITS) == Velocity()
    with pytest.raises(ValueError):
        follow(POINTS, POSE, [1, 0, 0], LIMITS)


def test_speed_profile_and_rolling_lookahead():
    defaults = Safety()
    sample = Path(__file__).resolve().parents[1] / "deploy/go2/safety.example.json"
    assert Safety.from_config(json.loads(sample.read_text())) == defaults
    for x in (0.18, 0.20, 0.25, 0.30, 0.43):
        assert follow([[x, 0, 0]], POSE, POSE, defaults) == Velocity(0.30, 0)
    # A passed intermediate waypoint isn't the end of a one-metre plan.
    for x in (0.03, 0.10, 0.18, 0.20):
        assert follow(POINTS, POSE, [x, 0, 0], defaults) == Velocity(0.30, 0)
    assert follow(POINTS[:2], POSE, [0.06, 0, 0], defaults) == Velocity(0.25, 0)
    assert follow(POINTS[:2], POSE, [0.12, 0, 0], defaults).forward_m_s == pytest.approx(0.20)
    assert follow(POINTS[:2], POSE, [0.16, 0, 0], defaults) == Velocity()
    assert follow(POINTS, POSE, [0.18, 0, 0], LIMITS) == Velocity(0.1, 0)


@pytest.mark.parametrize("sign", [-1, 1])
def test_drive_and_shadow_share_distinct_moving_and_stationary_yaw_limits(sign):
    for point, vx, rate in [
        ([0.30, 0.10 * sign, 0.3 * sign], 0.25, 0.30 * sign),
        ([0.20, 0.15 * sign, 0.6 * sign], 0, 0.50 * sign),
        ([0, 0, 0.9 * sign], 0, 0.50 * sign),
    ]:
        plan = proposal(points=[point] * 10)
        shadow = LocalControl(clock=Clock())
        live = LocalControl(Safety(), FakeMotor(), clock=Clock())
        for c in (shadow, live):
            fresh(c)
            c.remember(1, c.clock(), POSE)
            c.receive(plan, 1)
        line = agent.preview_line(shadow, plan["plan"], Safety())
        assert f"vx={vx:.3f} m/s yaw={rate:+.3f} rad/s" in line
        live.tick()
        live.clock.now += 0.04
        live.tick()
        assert live.motor.sent == ["stop", (vx, 0.0, rate)]
        assert live.telemetry()["output"] == [vx, rate]
        live.stop()
        assert live.motor.sent[-1] == "stop"


def test_lower_local_limits_apply_to_all_manoeuvres():
    limits = Safety.from_config({"safety": {"speed_m_s": 0.08, "yaw_rad_s": 0.18}})
    assert follow(POINTS, POSE, POSE, limits) == Velocity(0.08, 0)
    assert follow([[0.30, 0.10, 0]], POSE, POSE, limits) == Velocity(0.08, 0.18)
    assert follow([[0, 0, -0.8]], POSE, POSE, limits) == Velocity(0, -0.18)


@pytest.mark.parametrize("value", [0, -1, True, math.nan, math.inf, 0.501])
def test_invalid_motion_limits(value):
    with pytest.raises(ValueError):
        Safety(speed_m_s=value)
    with pytest.raises(ValueError):
        Safety(yaw_rad_s=value)


def test_forward_ceiling_is_independent_of_turn_ceiling():
    with pytest.raises(ValueError):
        Safety(speed_m_s=0.301)


@pytest.mark.parametrize("sign", [-1, 1])
def test_turn_then_walk_tracks_only_the_stationary_prefix(sign):
    # A Go2 camera prediction and its mirror. The 18 cm look-ahead is behind
    # the source x-axis, but the first five samples explicitly rotate in place.
    path = [
        [0.001, 0.004, 0.316],
        [0.003, 0.004, 0.631],
        [0.004, 0.006, 0.944],
        [0.005, 0.008, 1.250],
        [0.008, 0.012, 1.544],
        [-0.007, 0.160, 1.673],
        [-0.021, 0.310, 1.658],
        [-0.034, 0.459, 1.649],
        [-0.045, 0.608, 1.647],
        [-0.057, 0.758, 1.648],
    ]
    points = [[x, sign * y, sign * a] for x, y, a in path]
    assert follow(points, POSE, POSE, LIMITS) == Velocity(0, sign * LIMITS.yaw_rad_s)
    assert follow(points, POSE, [0.06, 0, 0], LIMITS) == Velocity()
    assert follow(points[5:], POSE, POSE, LIMITS) == Velocity()
    c = LocalControl(LIMITS, FakeMotor(), clock=Clock())
    fresh(c)
    c.remember(1, c.clock(), POSE)
    c.receive(proposal(points=points), 1)
    c.tick()
    c.clock.now += 0.04
    c.tick()
    assert c.motor.sent == ["stop", (0, 0, sign * LIMITS.yaw_rad_s)]
    c.last_camera -= 0.5
    c.tick()
    assert c.trip == "camera" and c.motor.sent[-1] == "stop"


@pytest.mark.parametrize(
    "headings, leg",
    [
        ([0.3, 0.6], [-0.3, -0.2, 0.6]),
        ([-0.3, 0.6], [0.3, 0.2, 0.6]),
        ([0.3, 0.6], [0.3, 0.2, -0.6]),
        ([0.3, 1.8], [-0.1, 0.3, 1.8]),
    ],
)
def test_mixed_turn_rejects_reverse_and_inconsistent_poses(headings, leg):
    points = [[0, 0, a] for a in headings] + [leg]
    assert follow(points, POSE, POSE, LIMITS) == Velocity()


def test_cloud_crop_strides_endian_and_sectors():
    settings = validate(
        dict(frame="scan", xyz_m=[0, 0, 0], rpy_rad=[0, 0, math.pi / 2], height_band_m=[0.1, 0.6])
    )
    msg = SimpleNamespace(
        is_bigendian=True,
        point_step=16,
        row_step=36,
        width=2,
        height=2,
        fields=[SimpleNamespace(name=n, offset=i * 4, datatype=7, count=1) for i, n in enumerate("xyz")],
        data=np.array(
            [[2, 0, 0.2, 5, 0, 1, 0.4, 0, 7], [0.1, 0, 0, 0, 0, 0, math.nan, 0, 0]], dtype=">f4"
        ).tobytes(),
    )
    ranges = cloud(msg, settings)
    assert ranges.count(None) == 34 and ranges[9] == 2 and ranges[18] == 1
    with pytest.raises(ValueError):
        validate({**settings, "height_band_m": [0.2, 0.3]})
    msg.fields[0].datatype = 8
    with pytest.raises(ValueError):
        cloud(msg, settings)


def test_route_refuses_default_wifi(monkeypatch):
    monkeypatch.setattr(
        agent.subprocess,
        "check_output",
        lambda *a, **kw: '[{"dev":"wlan0","prefsrc":"192.168.1.23","gateway":"192.168.1.1"}]',
    )
    assert agent.interface_for_robot() is None
    monkeypatch.setattr(
        agent.subprocess, "check_output", lambda *a, **kw: '[{"dev":"eth9","prefsrc":"192.168.123.77"}]'
    )
    assert agent.interface_for_robot() == "eth9"


@pytest.mark.parametrize(
    "destination, prefix",
    [
        ("root@localhost:2223", "ssh://root@localhost:2223"),
        ("ssh root@localhost -p 2223", "ssh://root@localhost:2223"),
        ("ssh -p 2223 root@localhost", "ssh://root@localhost:2223"),
        ("gpu-test", "gpu-test:"),
    ],
)
def test_clone_address(destination, prefix):
    root = Path(__file__).resolve().parents[1]
    cmd = subprocess.check_output(["bash", "scripts/go2.sh", "clone", destination], cwd=root, text=True)
    assert shlex.split(cmd) == ["git", "clone", "--", prefix + str(root), "DuplexNav"]


@pytest.mark.parametrize("destination", ["", "gpu:0", "gpu:65536", "-oProxyCommand=x", "gpu:22;echo"])
def test_clone_rejects_invalid_addresses(destination):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["bash", "scripts/go2.sh", "clone", destination], cwd=root, capture_output=True)
    assert result.returncode == 2 and not result.stdout


@pytest.mark.parametrize("action", ["install", "sdk"])
def test_mac_install_uses_checkout_files_only(tmp_path, monkeypatch, action):
    root = Path(__file__).resolve().parents[1]
    checkout = tmp_path / "Mac checkout"
    deploy = checkout / "deploy/go2"
    deploy.mkdir(parents=True)
    for name in (
        "mac.sh",
        "ssh_target.sh",
        "orin.sh",
        "orin.example",
        "safety.example.json",
        "sdk.sh",
        "sdk.lock",
    ):
        shutil.copyfile(root / "deploy/go2" / name, deploy / name)
    extras = {"sdk.sh", "sdk.lock"}
    (deploy / "sdk-cache").mkdir()
    (deploy / "sdk-cache/private-file").touch()
    for line in (deploy / "sdk.lock").read_text().splitlines():
        digest, file, url = line.split()
        assert len(digest) == 64 and url.startswith("https://")
        extras.add("sdk-cache/" + file)
        (deploy / "sdk-cache" / file).touch()
    sources = ["adapters/__init__.py"] + [
        f"adapters/go2/{m}.py" for m in ("__init__", "agent", "control", "lidar", "sensors", "velocity")
    ]
    (checkout / "adapters/go2").mkdir(parents=True)
    for name in sources:
        shutil.copyfile(root / name, checkout / name)
    monkeypatch.delenv("GPU_SSH", raising=False)
    monkeypatch.delenv("ORIN_SSH", raising=False)
    subprocess.run(
        ["bash", "deploy/go2/mac.sh", "setup"],
        cwd=checkout,
        input="ssh root@localhost -p 2223\norin-test\n",
        text=True,
        check=True,
    )
    assert (deploy / "hosts.local").read_text().splitlines() == ["ssh://root@localhost:2223", "orin-test"]
    (deploy / "safety.json").write_text("private")
    (checkout / "adapters/go2/policy.py").write_text("GPU only")
    wheel = "websockets-13.1-py3-none-any.whl"
    (deploy / wheel).touch()
    # Capture the exact tar stream while isolating the installer from the network.
    for name, command in {
        "ssh": 'printf "%s\\n" "$@" > "$TEST_STREAM.args"\ncat > "$TEST_STREAM"',
        "shasum": "cat >/dev/null",
        "curl": "exit 1",
    }.items():
        binary = tmp_path / name
        binary.write_text("#!/bin/sh\n" + command + "\n")
        binary.chmod(0o700)
    stream = tmp_path / "stream.tar.gz"
    monkeypatch.setenv("TEST_STREAM", str(stream))
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    subprocess.run(
        ["bash", "deploy/go2/mac.sh", "tunnel"], cwd=checkout, check=True, stdin=subprocess.DEVNULL
    )
    ssh_args = Path(str(stream) + ".args")
    assert ssh_args.read_text().splitlines()[-1] == "ssh://root@localhost:2223"
    subprocess.run(["bash", "deploy/go2/mac.sh", action], cwd=checkout, check=True)
    assert ssh_args.read_text().splitlines()[-2] == "orin-test"
    assert "bash orin.sh " + action + " " in ssh_args.read_text()
    with tarfile.open(stream, "r:gz") as files:
        expected = {*sources, "orin.sh", "orin.example", "safety.example.json", wheel}
        assert set(files.getnames()) == (expected | extras if action == "sdk" else expected)
        for name in sources:
            data = files.extractfile(name).read()
            assert data == (root / name).read_bytes()
            ast.parse(data, feature_version=(3, 8))


def test_orin_missing_sdk_and_repair(tmp_path, monkeypatch):
    """Reproduce the failed preflight and ensure only a verified install records a version."""
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fake"))
    base = tmp_path / ".local/share/duplexnav-go2"
    base.mkdir(parents=True)
    config = tmp_path / ".config/duplexnav-go2"
    config.mkdir(parents=True)
    settings = (
        f"SDK_PYTHON='{sys.executable}'\nROS_PYTHON='{tmp_path}/absent'\n"
        f"CLOUD_TOPIC='/utlidar/cloud'\nexport PYTHONPATH='{tmp_path}/fake'\n"
    )
    (config / "orin.env").write_text(settings)
    for file in ("orin.sh", "safety.example.json"):
        shutil.copyfile(root / "deploy/go2" / file, base / file)
    for name, content in {
        "fake/unitree_sdk2py.py": "raise ModuleNotFoundError('unitree_sdk2py')",
    }.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def run(*args):
        return subprocess.run(["bash", "orin.sh", *args], cwd=base, text=True, capture_output=True)

    result = run("install", "abc123abc123")
    assert result.returncode != 0 and "mac.sh sdk" in result.stderr
    assert (base / "REVISION").read_text().strip() == "unknown"
    result = run("shadow")
    assert result.returncode != 0 and "unitree_sdk2py" in result.stderr and "Traceback" not in result.stderr
    # Simulate the import surface of a private install without loading a real robot SDK.
    for name, content in {
        "sdk2/site/unitree_sdk2py/__init__.py": "",
        "sdk2/site/unitree_sdk2py/core/channel.py": "ChannelFactoryInitialize=ChannelSubscriber=object",
        "sdk2/site/unitree_sdk2py/go2/video/video_client.py": "VideoClient=object",
        "sdk2/site/unitree_sdk2py/idl/unitree_go/msg/dds_.py": "SportModeState_=object",
        "adapters/go2/agent.py": "",
    }.items():
        target = base / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    for name in ("control.py", "velocity.py"):
        shutil.copyfile(root / "adapters/go2" / name, base / "adapters/go2" / name)
    # Use a local checksum stub for this empty collector fixture.
    checksum = tmp_path / "sha256sum"
    checksum.write_text("#!/bin/sh\ncat >/dev/null\n")
    checksum.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    result = run("install", "abc123abc123")
    assert result.returncode == 0, result.stderr
    assert "SDK2 + OpenCV OK" in result.stdout
    assert "前进 0.30 m/s · 慢行 0.25 m/s · 行进转向 0.30 rad/s · 原地转向 0.50 rad/s" in result.stdout
    assert "跳过可选雷达显示" in result.stderr
    assert not (config / "safety.json").exists()
    assert (base / "REVISION").read_text().strip() == "abc123abc123"
    assert (config / "orin.env").read_text() == settings
    old = '{"safety":{"speed_m_s":0.08,"yaw_rad_s":0.18}}'
    (config / "safety.json").write_text(old)
    result = run("install", "abc123abc123")
    assert result.returncode == 0 and "前进 0.08 m/s" in result.stdout and "已保留" in result.stdout
    assert (config / "safety.json").read_text() == old


def test_private_sdk_does_not_leak_into_foxy(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "private/SDK:foxy")
    monkeypatch.setenv("CYCLONEDDS_HOME", "private/dds")
    monkeypatch.setenv("DUPLEX_ROS_PYTHONPATH", "foxy")
    monkeypatch.setenv("DUPLEX_ROS_CYCLONEDDS_HOME", "")
    env = ros_environment()
    assert env["PYTHONPATH"] == "foxy"
    assert "CYCLONEDDS_HOME" not in env and "DUPLEX_ROS_CYCLONEDDS_HOME" not in env
    assert os.environ["CYCLONEDDS_HOME"] == "private/dds"


def test_auth_and_pair_once(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RUNS", tmp_path / "runs")
    key = "tests-only-private-phrase"
    app = create_app(key=key, static_root=tmp_path / "no-frontend")
    with TestClient(app) as c:
        assert c.get("/v1/go2").status_code == 401
        assert c.post("/v1/login", headers=CLIENT, json=dict(key=key)).is_success
        assert c.get("/v1/go2").json()["commit"] == app.state.go2.commit
        assert (
            c.post(
                "/v1/go2/action", headers={**CLIENT, "origin": "https://other.test"}, json=dict(op="pair")
            ).status_code
            == 403
        )
        code = c.post("/v1/go2/action", headers=CLIENT, json=dict(op="pair")).json()["code"]
        auth = {"Authorization": "Bearer " + code}
        for dest, headers in [("watch", {}), ("edge", {}), ("edge", {**auth, **CLIENT})]:
            with (
                pytest.raises(WebSocketDisconnect),
                c.websocket_connect("/v1/go2/" + dest, headers=headers),
            ):
                pass
        with c.websocket_connect("/v1/go2/edge", headers=auth) as e:
            e.send_json({**HELLO, "commit": "deadbeef0000"})
            assert e.receive_json()["mode"] == "shadow"
            assert c.get("/v1/go2").json()["device"]["commit"] == "deadbeef0000"
            data = dict(seq=1, revision=0, telemetry={}, image=jpeg(), captured=1)
            e.send_json(data)
            assert not e.receive_json()["run"]
            assert c.get("/v1/go2").json()["image"] == ""
            with c.websocket_connect("/v1/go2/watch", headers=CLIENT) as w:
                w.send_json(dict(visible=True, tab=USER[1], last=""))
                snapshot = w.receive_json()
                assert snapshot["image"] == data["image"]
                assert code not in str(snapshot)
                w.send_json(dict(visible=False, tab=USER[1], last=""))
                hidden = w.receive_json()
                assert not hidden["image"] and not hidden["key"]
                w.send_json(dict(visible=True, tab=USER[1], last=hidden["key"]))
                assert w.receive_json()["image"] == data["image"]
            e.send_json(data)
            with pytest.raises(WebSocketDisconnect):
                e.receive_json()
        with pytest.raises(WebSocketDisconnect), c.websocket_connect("/v1/go2/edge", headers=auth):
            pass


class Navigator:
    session_id = ""
    dt = 0.1
    reconnects = 0

    def __init__(self):
        self.ready = threading.Event()

    def reset(self, session, instruction):
        self.session_id = session

    def predict(self, frame):
        assert self.ready.wait(timeout=2)
        return Prediction(False, tuple(map(tuple, POINTS)), 40, 1)

    def close(self):
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["trajectory", "expired"])
async def test_faulted_view_holds_without_restarting(tmp_path, fault):
    hub = Hub(tmp_path, clock=Clock())
    device = hub.connect(Hello(**dict(HELLO, mode="live")))
    hub.watchers[USER] = hub.clock() + 8
    first = Sample(seq=1, captured=1, image=jpeg(), revision=0, telemetry={"block": ""})
    await hub.edge_reply(first)
    start = Action(op="start", device=device, confirm_live=True, text="fixture")
    hub.command(start, USER)
    detail = "轨迹 #1 · 目标点位于机身后方" if fault == "trajectory" else fault
    for seq in (2, 3):
        frame = Sample(
            seq=seq,
            captured=seq,
            image=jpeg(),
            revision=hub.revision,
            telemetry=dict(ack=1, receipt="halt", block=fault, trip=detail),
        )
        reply = await hub.edge_reply(frame)
        assert not reply["run"] and not reply["plan"] and hub.id == device
        assert "运动锁定" in hub.events[0]["text"]
        with pytest.raises(HTTPException):
            hub.command(Action(op="resume", device=device, confirm_live=True, revision=hub.revision), USER)
    assert len([e for e in hub.events if "运动锁定" in e["text"]]) == 1
    hub.detach("test")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ready", "hold", "lease", "timeout", "disconnect"])
async def test_result_during_upload(tmp_path, monkeypatch, case):
    nav = Navigator()
    hub = Hub(tmp_path, lambda *a, **kw: FieldPolicy(*a, navigator=nav, **kw), clock=Clock())
    device = hub.connect(Hello(**HELLO))

    def frame(seq):
        return Sample(seq=seq, captured=seq, image=jpeg(), revision=hub.revision, telemetry={}, rtt=24)

    await hub.edge_reply(frame(1))
    hub.command(Action(op="start", text="test", device=device), USER)
    assert (await hub.edge_reply(frame(2)))["plan"] is None
    task = hub.policy.pending
    assert task is not None
    monkeypatch.setattr("gateway.go2.RESULT_GRACE", 0.001 if case == "timeout" else 0.5)

    def during_wait():
        if case == "hold":
            hub.hold("test")
        if case == "lease":
            hub.clock.now += 2
        if case == "disconnect":
            hub.detach("test")
        if case != "timeout":
            nav.ready.set()

    asyncio.get_running_loop().call_soon(during_wait)
    try:
        if case == "disconnect":
            with pytest.raises(ValueError, match="device changed"):
                await hub.edge_reply(frame(3))
            return
        reply = await hub.edge_reply(frame(3))
        if case == "ready":
            assert reply["plan"]["source"] == 2 and reply["seq"] == 3
        elif case == "timeout":
            assert reply["run"] and reply["plan"] is None and not task.done()
        else:
            assert not reply["run"] and reply["plan"] is None
    finally:
        nav.ready.set()
        await asyncio.gather(task, return_exceptions=True)
        if hub.id:
            hub.detach("test")


def test_only_advance_a_new_confirmed_receipt(monkeypatch):
    clock = Clock()
    ctrl = SimpleNamespace(active=True, receipt="sent")
    done = SimpleNamespace(wait=lambda dt: setattr(clock, "now", clock.now + dt), is_set=lambda: False)
    monkeypatch.setattr(agent, "time", SimpleNamespace(monotonic=clock))
    for new, receipt, delay in [(False, "sent", 0.16), (True, "sent", 0.09), (True, "queued", 0.16)]:
        start = clock()
        ctrl.receipt = receipt
        agent.wait_for_frame(ctrl, done, start, new)
        assert clock() - start == pytest.approx(delay)
        assert ctrl.receipt == receipt


@pytest.mark.asyncio
async def test_late_result_pause_tab_and_resume(tmp_path):
    nav = Navigator()
    hub = Hub(tmp_path, lambda *a, **kw: FieldPolicy(*a, navigator=nav, **kw), clock=Clock())
    otp = hub.command(Action(op="pair"), USER)
    hub.clock.now += 181
    assert not hub.consume("Bearer " + otp["code"])
    device = hub.connect(Hello(**{**HELLO, "mode": "live"}))

    def act(op, text="", who=USER, confirm=True, rev=None):
        return hub.command(
            Action(
                op=op,
                device=device,
                text=text,
                revision=hub.revision if rev is None else rev,
                confirm_live=confirm,
            ),
            who,
        )

    def send(seq, block=""):
        return hub.sample(
            Sample(seq=seq, captured=seq, image=jpeg(), revision=hub.revision, telemetry={"block": block})
        )

    send(1)
    with pytest.raises(HTTPException):
        act("start", "go ahead")
    hub.watchers[USER] = hub.clock() + 8
    with pytest.raises(HTTPException):
        act("start", "go ahead", confirm=False)
    act("start", "go ahead")
    send(2)
    p = hub.policy
    with pytest.raises(HTTPException):
        act("replace", "turn left", ("other", "tab"))
    act("hold")
    nav.ready.set()
    await asyncio.wait_for(p.pending, 2)
    assert not p.waiting and not p.last and p.r.state == "HELD"
    decisions = p.r.decision
    assert not send(3)["run"] and p.r.decision == decisions
    with pytest.raises(HTTPException):
        act("resume", rev=0)
    act("resume")
    send(4)
    await asyncio.wait_for(p.pending, 2)
    assert send(5)["plan"]["source"] == 4
    assert not send(6, "state")["run"] and not p.waiting
    assert not send(7)["run"]
    act("resume")
    hub.clock.now += 2
    hub.check()
    assert p.r.state == "HELD" and not p.waiting
    act("end")
    hub.detach("test")


def test_portal_stops_on_absent_or_expired_native_switch():
    c = moving()
    c.avoidance = (True, c.clock())
    assert c.block() == ""
    c.avoidance = (True, c.clock() - 0.41)
    c.tick()
    assert c.trip == "avoidance_unknown" and c.motor.sent[-1] == "stop"
    c.avoidance = (True, c.clock())
    assert c.block() == "avoidance_unknown"


def test_portal_distinguishes_off_from_stale_without_arming():
    c = LocalControl(LIMITS, FakeMotor(), clock=Clock())
    fresh(c)
    c.remember(1, c.clock(), POSE)
    c.avoidance = (False, c.clock())
    assert c.telemetry()["block"] == "avoidance_off"
    c.clock.now += 0.42
    assert c.block() == "avoidance_unknown"
    c.avoidance = (None, c.clock())
    assert c.block() == "avoidance_unknown"
    c.avoidance = (False, c.clock())
    c.receive(proposal(), 1)
    c.tick()
    assert c.trip == "avoidance_off" and not c.motor.sent
