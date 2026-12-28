"""One pairing, one transport. Explicit local opt-in is required for any SDK motion."""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from adapters.go2.control import FRAME_TTL, MCF_FREEWALK, SCAN_TTL, STATE_TTL, Safety, follow
from adapters.go2.sensors import Native, Replay, avoidance_client, check_avoidance, confirm_mcf, mode_client


def interface_for_robot():
    """Use the OS route, never the WLAN address used by the operator to SSH in."""
    try:
        route = subprocess.check_output(["ip", "-j", "route", "get", "192.168.123.161"], text=True)
        entry = json.loads(route)[0]
        if "gateway" not in entry and entry.get("prefsrc", "").startswith("192.168.123."):
            return entry["dev"]
    except (OSError, subprocess.CalledProcessError, KeyError, ValueError, IndexError):
        pass
    return None


def open_link(port, key):
    import websockets
    from websockets.sync.client import connect

    options = {"proxy": None} if int(websockets.__version__.split(".")[0]) >= 15 else {}
    return connect(
        "ws://127.0.0.1:%d/v1/go2/edge" % port,
        additional_headers={"Authorization": "Bearer " + key},
        open_timeout=6,
        close_timeout=1,
        max_size=32768,
        compression=None,
        **options,
    )


def packet(ctrl, seq, captured, pose, jpeg, rtt):
    if len(jpeg) > 170 * 1024:
        raise ValueError("JPEG exceeds edge budget")
    ctrl.remember(seq, captured, pose)
    return dict(
        seq=seq,
        revision=ctrl.revision,
        captured=captured,
        image=base64.b64encode(jpeg).decode("ascii"),
        telemetry=ctrl.telemetry(),
        rtt=rtt,
    )


def preview_line(ctrl, proposal, limits):
    """Describe one acknowledged suggestion without changing control state."""
    prefix = "只读 · 源帧 #%d · %s" % (ctrl.ack, ctrl.receipt)
    if ctrl.receipt != "preview" or proposal.get("source") != ctrl.ack:
        return prefix + " · 跳过计算"
    frame = next((f for f in ctrl.frames if f[:2] == (ctrl.ack, ctrl.revision)), None)
    state = ctrl.state
    now = ctrl.clock()
    if frame is None or not 0 <= now - frame[2] < FRAME_TTL:
        return prefix + " · 源帧过期"
    if frame[3] is None or not state or not 0 <= now - state["t"] < STATE_TTL:
        return prefix + " · 缺少新鲜位姿"
    points = proposal.get("points")
    if not isinstance(points, list) or len(points) != 10:
        return prefix + " · 轨迹点数异常"
    try:
        v = follow(points, frame[3], state["pose"], limits)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError):
        return prefix + " · 轨迹或位姿异常"
    if v.forward_m_s:
        action = "前进"
    elif v.yaw_rad_s:
        action = "原地左转" if v.yaw_rad_s > 0 else "原地右转"
    else:
        action = "零速度"
    return (
        f"{prefix} · {action} · 估算 vx={v.forward_m_s:.3f} m/s "
        f"yaw={v.yaw_rad_s:+.3f} rad/s · 帧龄 {(now - frame[2]) * 1000:.0f} ms"
    )


def wait_for_frame(ctrl, done, captured, new_plan):
    # The server can't start the next prediction until a frame carries the
    # executed receipt. Advance only that frame, never synthesize an ack.
    deadline = captured + 0.16
    if new_plan and ctrl.active:
        done.wait(max(0, captured + 0.09 - time.monotonic()))
        while not done.is_set() and ctrl.receipt == "queued":
            left = deadline - time.monotonic()
            if left <= 0:
                break
            done.wait(min(0.005, left))
    else:
        done.wait(max(0, deadline - time.monotonic()))


def stream(source, link, hello, *, limit=None, preview_limits=None, cancel=None, portal=False):
    ctrl = source.ctrl
    done = threading.Event()

    def guard():
        while not done.wait(0.04):
            ctrl.tick()

    timer = threading.Thread(target=guard, daemon=True)
    timer.start()
    try:
        link.send(json.dumps(hello))
        greeting = json.loads(link.recv(timeout=5))
        if greeting["mode"] != hello["mode"] or greeting["protocol"] != "go2.v1":
            raise RuntimeError("wrong server protocol")
        print("Paired:", greeting["id"], hello["mode"], flush=True)
        seq, rtt = 0, None
        while limit is None or seq < limit:
            if cancel is not None and cancel.is_set():
                break
            captured = time.monotonic()
            state = ctrl.state
            pose = state["pose"] if state and captured - state["t"] < STATE_TTL else None
            jpeg = source.image()
            if cancel is not None and cancel.is_set():
                break
            seq += 1
            frame = packet(ctrl, seq, captured, pose, jpeg, rtt)
            telemetry = frame["telemetry"]
            if portal and telemetry["trip"] == "trajectory" and ctrl.trajectory_reason:
                # Preserve the machine-readable block. The gateway displays
                # the trip text in its event history, including the source ID.
                telemetry["trip"] = f"轨迹 #{telemetry['ack']} · {ctrl.trajectory_reason}"[:40]
            if hello["mode"] == "shadow" and frame["telemetry"]["keys"] is None:
                preview = getattr(source, "preview", None)
                if preview is not None:
                    frame["telemetry"]["keys"] = preview.keys()
            t = time.monotonic()
            link.send(json.dumps(frame, separators=(",", ":"), allow_nan=False))
            answer = json.loads(link.recv(timeout=2))
            rtt = round((time.monotonic() - t) * 1000, 1)
            previous_ack = ctrl.ack
            ctrl.receive(answer, seq)
            if hello["mode"] == "shadow" and preview_limits is not None and ctrl.ack != previous_ack:
                print(preview_line(ctrl, answer["plan"], preview_limits), flush=True)
            if portal and ctrl.trip in {"trajectory", "expired"} and not ctrl.armed and not ctrl.active:
                # No rearm: the controller retains the latched trip and rejects
                # all proposals. Keep the diagnostic view at a reduced rate.
                if telemetry["block"] != ctrl.trip:
                    continue
                done.wait(0.45)
                continue
            if ctrl.trip:
                print("Local interlock latched:", ctrl.trip, "· closing session", flush=True)
                # Report the latched reason to the console before leaving the link.
                link.send(json.dumps({"trip": ctrl.trip}))
                break
            if seq == 1 or seq % 30 == 0:
                print("Frame", seq, "RTT", rtt, "ms", ctrl.receipt, ctrl.block(), flush=True)
            wait_for_frame(ctrl, done, captured, ctrl.ack != previous_ack)
    finally:
        done.set()
        ctrl.stop()
        timer.join(timeout=1)


def cloud_age_bounds(scan, start, end, replies):
    """Conditional estimate only: the lidar and the RPC writer must share a clock."""
    if not scan or not 0 < end - start < SCAN_TTL * 1e9:
        return None
    received = scan.get("received_ns", 0)
    stamp = scan.get("stamp_ns", 0)
    if stamp <= 0 or not 0 <= received - end < SCAN_TTL * 1e9:
        return None
    # This SDK uses monotonic_ns() as its request ID. Reject ambiguous matches.
    matches = [(request, remote) for request, remote in replies if start <= request <= end]
    if len(matches) != 1:
        return None
    request, remote = matches[0]
    if remote <= 0:
        return None
    low = received - end + remote - stamp
    high = received - request + remote - stamp
    return low / 1e6, high / 1e6


def report_cloud_clock(client, ctrl):
    """Compare timestamps without writing either device clock or changing scan validity."""
    from unitree_sdk2py.comm.motion_switcher.motion_switcher_api import MOTION_SWITCHER_API_ID_CHECK_MODE
    from unitree_sdk2py.core.channel import ChannelSubscriber
    from unitree_sdk2py.idl.unitree_api.msg.dds_ import Response_

    replies = deque(maxlen=32)

    def observe(msg):
        identity = msg.header.identity
        if identity.api_id == MOTION_SWITCHER_API_ID_CHECK_MODE and msg.header.status.code == 0:
            replies.append((identity.id, msg.sample_info.source_timestamp))

    sub = ChannelSubscriber("rt/api/motion_switcher/response", Response_)
    sub.Init(observe)
    ages = []
    try:
        time.sleep(0.3)
        for _ in range(5):
            start = time.monotonic_ns()
            code, _ = client.CheckMode()
            end = time.monotonic_ns()
            if code != 0:
                break
            time.sleep(0.2)
            bounds = cloud_age_bounds(ctrl.scan, start, end, list(replies))
            if bounds is not None:
                ages.append(bounds)
    finally:
        sub.Close()
    if ages:
        print(
            "LiDAR age estimate assuming a shared robot clock: %.1f .. %.1f ms (%d probes). "
            "Diagnostic only, no time correction applied."
            % (min(a for a, b in ages), max(b for a, b in ages), len(ages))
        )
    else:
        print("LiDAR clock comparison unavailable: no matching query and cloud.")


def report_controller(modes, ctrl):
    """Query which firmware controller owns the state fields, without switching it."""
    try:
        client = mode_client(0.25)
        code, info = client.CheckMode()
        name = info.get("name") if code == 0 and isinstance(info, dict) else None
        print("Motion controller:", name or "unknown", "query status:", code)
        if name == "mcf":
            matched = modes == {(0, MCF_FREEWALK)} and confirm_mcf(client) >= 0
            print("MCF FreeWalk field match:", matched, "(does not enable motion)")
            if ctrl.scan:
                report_cloud_clock(client, ctrl)
    except Exception as exc:
        print("Motion controller query unavailable:", type(exc).__name__)


def check(source):
    counts = dict(camera=0, state=0, cloud=0, controller=0)
    raw_times = []
    modes = set()
    lowstate = 0
    for _ in range(8):
        try:
            print("JPEG bytes:", len(source.image()))
            counts["camera"] += 1
        except (ValueError, RuntimeError) as err:
            print(err)
        t = source.ctrl.telemetry()
        if source.preview is not None and source.preview.keys() is not None:
            lowstate += 1
        state, scan = source.ctrl.state, source.ctrl.scan
        if state and t["state_age"] is not None and t["state_age"] < STATE_TTL:
            modes.add((state["mode"], state["error"]))
        if scan and scan.get("source_age_s") is not None:
            raw_times.append(scan["source_age_s"])
        counts["state"] += int(t["state_age"] is not None and t["state_age"] < STATE_TTL)
        counts["cloud"] += int(
            t["scan_age"] is not None
            and t["scan_age"] < SCAN_TTL
            and any(p is not None for p in t["ranges"])
        )
        counts["controller"] += int(t["keys"] is not None)
        print(json.dumps(t, allow_nan=False), flush=True)
        time.sleep(1)
    print("Fresh samples out of 8:", counts)
    report_controller(modes, source.ctrl)
    print("SportModeState (mode, error_code):", sorted(modes))
    print("LowState remote samples (preview only):", lowstate)
    if raw_times:
        valid = sum(0 <= age < SCAN_TTL for age in raw_times)
        print(
            "LiDAR source age at receipt: %.3f .. %.3f s, within limit: %d/%d"
            % (min(raw_times), max(raw_times), valid, len(raw_times))
        )
    print("Sensor check only. This does not authorize motion.")
    if min(counts["camera"], counts["state"]) < 4:
        raise SystemExit("Incomplete sensors. Check DDS_NIC, camera and SportModeState.")


def portal_stream(source, link, hello):
    """Monitor the native switch independently of the camera and control timer."""
    ctrl = source.ctrl
    ctrl.avoidance = (None, float("-inf"))
    client = avoidance_client()
    done = threading.Event()

    def watch():
        previous = None
        try:
            while not done.is_set():
                enable = False
                if select.select([sys.stdin], [], [], 0)[0]:
                    if sys.stdin.readline(64) != "enable-avoidance\n":
                        break
                    enable = True
                state = check_avoidance(ctrl, client, enable=enable)
                if state != previous or enable:
                    print("Avoidance:", state, flush=True)
                    previous = state
                done.wait(0.15)
        finally:
            if not done.is_set():
                ctrl.stop("link")
                done.set()

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        stream(source, link, hello, cancel=done, portal=True)
    finally:
        done.set()
        watcher.join(timeout=1)


def main():
    # SSH hangup and service shutdown must also run the disarm/cleanup blocks.
    for signum in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, signal.default_int_handler)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--interface", help="internal Go2 DDS NIC, defaults to direct 192.168.123.x route")
    cli.add_argument("--cloud", default="/utlidar/cloud", help="Foxy PointCloud2 topic")
    cli.add_argument("--ros-python", default="/usr/bin/python3")
    cli.add_argument("--camera", choices=["pinhole", "fisheye"], default="pinhole")
    cli.add_argument("--port", type=int, default=17861)
    cli.add_argument("--config", type=Path, help="optional motion limits and LiDAR display settings")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--frames", type=Path, help="replay a directory of JPEGs without importing SDK2")
    mode.add_argument("--check", action="store_true", help="local read-only checks without a cloud session")
    mode.add_argument("--drive", action="store_true", help="enable SDK2 motion for confirmed live tasks")
    mode.add_argument("--portal", action="store_true", help="Mac portal live session over SSH pipes")
    args = cli.parse_args()
    interface = (args.interface or interface_for_robot()) if not args.frames else "replay"
    if not args.frames and interface not in {n for i, n in socket.if_nameindex()}:
        cli.error("select the internal DDS NIC with --interface after checking ip -br -4 addr")
    config = json.loads(args.config.read_text()) if args.config else None
    if args.portal:
        args.drive = True
        print("LIVE · Mac portal · monitoring native avoidance", flush=True)
    elif args.drive:
        print("LIVE · LiDAR and radio are display only. Keep a separate stop available.", flush=True)
    mode_name = "replay" if args.frames else "live" if args.drive else "shadow"
    source = (
        Replay(args.frames)
        if args.frames
        else Native(interface, args.cloud, config, args.drive, ros_python=args.ros_python)
    )
    try:
        if args.check:
            print("Read only on", interface, "· no video is saved or transmitted")
            check(source)
            return
        from websockets.exceptions import ConnectionClosedOK, WebSocketException

        if args.portal:
            print("Portal ready", flush=True)
            token = sys.stdin.readline(128).strip()
        else:
            token = getpass.getpass("Paste single-use pairing code: ").strip()
        if not token.isascii() or not 24 <= len(token) <= 100:
            cli.error("invalid pairing code")
        hello = dict(
            protocol="go2.v1",
            mode=mode_name,
            interface=interface,
            camera=args.camera,
            commit=os.environ.get("DUPLEX_GO2_REVISION", "unknown"),
        )
        try:
            with open_link(args.port, token) as link:
                if args.portal:
                    return portal_stream(source, link, hello)
                if mode_name != "shadow":
                    return stream(source, link, hello)
                try:
                    preview_limits = Safety.from_config(config)
                except (AttributeError, TypeError, ValueError):
                    print("限速配置无效，跳过速度预览。", flush=True)
                    preview_limits = None
                else:
                    print("只读 · 速度为轨迹估算值，未连接运动接口。", flush=True)
                # The SDK may turn KeyboardInterrupt inside GetImageSample into
                # an RPC error. In preview only, let the pending camera call finish.
                cancel = threading.Event()
                previous = signal.signal(signal.SIGINT, lambda *_: cancel.set())
                try:
                    stream(source, link, hello, preview_limits=preview_limits, cancel=cancel)
                finally:
                    signal.signal(signal.SIGINT, previous)
                if cancel.is_set():
                    print("只读联调已结束。", flush=True)
        except ConnectionClosedOK:
            print("Gateway closed the session.")
        except (WebSocketException, OSError, TimeoutError) as err:
            raise SystemExit(
                "Connection failed (%s). Check both SSH tunnels, then request a new pairing code."
                % type(err).__name__
            ) from None
    except KeyboardInterrupt:
        print("Session closed")
    finally:
        source.close()


if __name__ == "__main__":
    main()
