"""Manage the loopback services for one checkout. Reuse ready services.

Only tmux sessions started by this checkout are eligible for shutdown. A port
in use with a mismatching protocol is an error, never a reason to kill a PID.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import os
import shlex
import socket
import subprocess
import time
from pathlib import Path

import httpx

from evaluation.runner import LOCAL, RUNS
from gateway.local_client import verify_instance
from gateway.services import probe_depth, probe_http, probe_nav
from gateway.store import listing
from memory.journal import load, save

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = LOCAL / "stack.json"
SERVICES = {
    "nav": ("NAV_PORT", 8050, "model.sh nav"),
    "vision": ("VISION_PORT", 8060, "model.sh vision"),
    "depth": ("MOGE_PORT", 8094, "geometry.sh"),
    "voice": ("VOICE_PORT", 8765, "voice.sh"),
    "recognizer": ("RECOGNIZER_PORT", 8766, "recognizer.sh"),
    "console": ("DUPLEX_PORT", 7861, "console.sh"),
}
FORWARD = """
DUPLEX_ROOT DUPLEX_LOCAL DUPLEX_RUNS DUPLEX_SIM_GPUS DUPLEX_PUBLIC_ORIGIN
AL_WALKER_ROOT ABOTN_REPO ABOTN_DATASET_ROOT ABOTN_PYTHON ABOTN_SCENES_ROOT ABOTN_GPU
ISAAC_SIM_PATH ISAACLAB_PATH XVI_SIM_DEPS_DIR XVI_REPO XVI_HOME
LIGHTNAV_ROOT LIGHTNAV_WEIGHTS VISION_WEIGHTS AMPHION_ROOT
NAV_GPU NAV_BATCH NAV_MEMORY NAV_BACKEND VISION_GPUS VISION_TP VISION_MEMORY
VOICE_GPU VOICE_SLOTS VOICE_LANGUAGE VOICE_FINAL_MS RECOGNIZER_GPU
MOGE_TOKENS LIGHTNAV_URL DUPLEX_VISION_URL DUPLEX_VOICE_URL DUPLEX_RECOGNIZER_URL DUPLEX_DEPTH_URL
""".split()


def endpoints():
    ports = {s: int(os.environ.get(var, default)) for s, (var, default, _) in SERVICES.items()}
    if len(set(ports.values())) != len(ports) or any(not 1 <= v <= 65535 for v in ports.values()):
        raise ValueError("choose distinct valid ports")
    for s, port in ports.items():
        os.environ[SERVICES[s][0]] = str(port)
        if s != "console":
            var = "LIGHTNAV_URL" if s == "nav" else "DUPLEX_" + s.upper() + "_URL"
            os.environ[var] = f"http://127.0.0.1:{port}/v1" if s == "vision" else f"ws://127.0.0.1:{port}"
    return ports


def occupied(port):
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


async def ready(name, port):
    if name == "nav":
        return await probe_nav()
    if name == "depth":
        return await probe_depth()
    if name != "console":
        return await probe_http(name)
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}/v1/", trust_env=False, timeout=3
    ) as client:
        await verify_instance(client, LOCAL)
        return True


async def probe(names, ports):
    async def check(name):
        try:
            return bool(await asyncio.wait_for(ready(name, ports[name]), timeout=4))
        except Exception:
            return False

    return dict(zip(names, await asyncio.gather(*(check(n) for n in names)), strict=True))


def sessions():
    result = subprocess.run(
        ["tmux", "list-sessions", "-F", "#{session_id} #{session_created} #{session_name}"],
        capture_output=True,
        text=True,
    )
    return {line.split(" ", 2)[2]: line.split(" ", 2)[:2] for line in result.stdout.splitlines()}


def session(name):
    return "duplex-stack-" + name + "-" + os.environ[SERVICES[name][0]]


def owned(name, registry, live):
    tag = session(name)
    return tag in live and registry.get(tag) == live[tag]


def start(name, registry):
    tag = session(name)
    if tag in sessions():
        raise RuntimeError(f"{tag} is already in use and not ready")
    env = {k: os.environ[k] for k in FORWARD + [v[0] for v in SERVICES.values()] if k in os.environ}
    if name == "depth":
        env["CUDA_VISIBLE_DEVICES"] = os.environ.get("DEPTH_GPU", "1")
    args = ["tmux", "new-session", "-d", "-s", tag, "-c", str(ROOT)]
    for k, v in env.items():
        args.extend(["-e", k + "=" + v])
    log = LOCAL / "logs" / f"stack-{name}.log"
    script = SERVICES[name][2]
    args.append(f"exec bash scripts/{script} >>{shlex.quote(str(log))} 2>&1")
    subprocess.run(args, check=True)
    registry[tag] = sessions()[tag]
    save(REGISTRY, registry)
    print(f"{name:<12} starting · {log}", flush=True)


async def manage(args):
    ports = endpoints()
    names = list(dict.fromkeys(args.services or SERVICES))
    registry = load(REGISTRY, {})
    live = sessions()
    if args.action == "down":
        targets = [n for n in reversed(names) if owned(n, registry, live)]
        if targets:
            ongoing = [
                x["run_id"]
                for x in listing(RUNS)
                if x["status"] == "running" or (x["managed"] and x["status"] == "queued")
            ]
            if ongoing:
                raise SystemExit(f"runs still in progress: {ongoing}")
            for name in ["voice", "recognizer"]:
                if name in targets:
                    activity = {}
                    try:
                        await probe_http(name, activity)
                    except httpx.HTTPError:
                        continue
                    if activity.get(name):
                        raise SystemExit(f"active {name} session")
        for name in targets:
            if owned(name, registry, sessions()):
                await asyncio.to_thread(
                    subprocess.run,
                    ["tmux", "send-keys", "-t", registry[session(name)][0] + ":", "C-c"],
                    check=True,
                )
                print(f"{name:<12} shutdown requested")
        deadline = time.monotonic() + args.timeout
        while targets:
            live = sessions()
            targets = [n for n in targets if owned(n, registry, live)]
            if not targets:
                break
            if time.monotonic() >= deadline:
                raise SystemExit(f"awaiting shutdown: {targets}")
            await asyncio.sleep(0.5)
        save(REGISTRY, {tag: v for tag, v in registry.items() if live.get(tag) == v})
        return
    state = await probe(names, ports)
    for name, ok in state.items():
        owner = "managed" if owned(name, registry, live) else ("external" if ok else "offline")
        print(
            f"{name:<12} 127.0.0.1:{ports[name]:<5} {'ready' if ok else 'not ready':<10} {owner}",
            flush=True,
        )
    pending = [n for n in names if not state[n]]
    if args.action == "status":
        raise SystemExit(int(bool(pending)))
    blocked = [
        n for n in pending if not owned(n, registry, live) and (occupied(ports[n]) or session(n) in live)
    ]
    if blocked:
        raise SystemExit(f"port or tmux session in use without a matching service: {blocked}")
    for name in pending:
        if not owned(name, registry, live):
            start(name, registry)
    deadline = time.monotonic() + args.timeout
    while pending:
        live = sessions()
        failed = [n for n in pending if not owned(n, registry, live)]
        if failed:
            raise SystemExit(f"services exited: {failed}, inspect {LOCAL}/logs/stack-*.log")
        if time.monotonic() >= deadline:
            raise SystemExit(f"startup still pending: {pending}")
        await asyncio.sleep(2)
        for name, ok in (await probe(pending, ports)).items():
            if ok:
                print(f"{name:<12} ready", flush=True)
                pending.remove(name)
    if "console" in names:
        print("Use bash scripts/console.sh url on the server to obtain the private login link.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["up", "status", "down"])
    cli.add_argument("services", nargs="*", metavar="SERVICE", help=", ".join(SERVICES))
    cli.add_argument("--timeout", type=int, default=1200)
    options = cli.parse_args()
    if set(options.services) - SERVICES.keys():
        cli.error(f"choose services from {', '.join(SERVICES)}")
    with (LOCAL / "stack.lock").open("a") as lock:
        if options.action != "status":
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(manage(options))
