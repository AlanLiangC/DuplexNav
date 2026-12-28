"""One pairing, one transport. Explicit local opt-in is required for any SDK motion."""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from adapters.go2.sensors import Native, Replay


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


def stream(source, link, hello, *, limit=None):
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
            captured = time.monotonic()
            state = ctrl.state
            pose = state["pose"] if state and captured - state["t"] < 0.25 else None
            jpeg = source.image()
            seq += 1
            frame = packet(ctrl, seq, captured, pose, jpeg, rtt)
            t = time.monotonic()
            link.send(json.dumps(frame, separators=(",", ":"), allow_nan=False))
            answer = json.loads(link.recv(timeout=2))
            rtt = round((time.monotonic() - t) * 1000, 1)
            ctrl.receive(answer, seq)
            if ctrl.trip:
                print("Local interlock latched:", ctrl.trip, "· closing session", flush=True)
                # Report the latched reason to the console before leaving the link.
                link.send(json.dumps({"trip": ctrl.trip}))
                break
            if seq == 1 or seq % 30 == 0:
                print("Frame", seq, "RTT", rtt, "ms", ctrl.receipt, ctrl.block(), flush=True)
            done.wait(max(0, 0.16 - (time.monotonic() - captured)))
    finally:
        done.set()
        ctrl.stop()
        timer.join(timeout=1)


def check(source):
    counts = dict(camera=0, state=0, cloud=0, controller=0)
    for _ in range(8):
        try:
            print("JPEG bytes:", len(source.image()))
            counts["camera"] += 1
        except (ValueError, RuntimeError) as err:
            print(err)
        t = source.ctrl.telemetry()
        counts["state"] += int(t["state_age"] is not None and t["state_age"] < 0.25)
        counts["cloud"] += int(
            t["scan_age"] is not None and t["scan_age"] < 0.35 and any(p is not None for p in t["ranges"])
        )
        counts["controller"] += int(t["keys"] is not None)
        print(json.dumps(t, allow_nan=False), flush=True)
        time.sleep(1)
    print("Fresh samples out of 8:", counts)
    if min(counts[k] for k in ("camera", "state", "cloud")) < 4:
        raise SystemExit("Incomplete sensors. Check DDS_NIC, camera and ROS PointCloud2 topic.")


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
    cli.add_argument("--config", type=Path, help="local measured extrinsics and safety limits")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--frames", type=Path, help="replay a directory of JPEGs without importing SDK2")
    mode.add_argument("--check", action="store_true", help="local read-only checks without a cloud session")
    mode.add_argument(
        "--drive", action="store_true", help="requires local commissioning and held controller"
    )
    args = cli.parse_args()
    interface = (args.interface or interface_for_robot()) if not args.frames else "replay"
    if not args.frames and interface not in {n for i, n in socket.if_nameindex()}:
        cli.error("select the internal DDS NIC with --interface after checking ip -br -4 addr")
    config = json.loads(args.config.read_text()) if args.config else None
    if args.drive:
        if not sys.stdin.isatty() or not config:
            cli.error("--drive requires an interactive terminal and --config")
        if (
            input("Verify clearance, manual takeover and independent stopping. Type GO2 LIVE: ")
            != "GO2 LIVE"
        ):
            cli.error("live operation cancelled")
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
                stream(source, link, hello)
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
