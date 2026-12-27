"""Probe the actual services used for the next run, with bounded caching."""

from __future__ import annotations

import asyncio
import json
import os
import time

import httpx
from websockets.asyncio.client import connect

from contracts.messages import PROTOCOL, Mode, Profile, RunSpec
from evaluation.catalog import catalog
from evaluation.runner import LOCAL
from memory.journal import load
from nav.camera import PROTOCOL as DEPTH_PROTOCOL


def service_url(kind):
    return {
        "nav": os.getenv("LIGHTNAV_URL", "ws://127.0.0.1:8050"),
        "vision": os.getenv("DUPLEX_VISION_URL", "http://127.0.0.1:8060/v1").rstrip("/"),
        "recognizer": os.getenv("DUPLEX_RECOGNIZER_URL", "ws://127.0.0.1:8766").rstrip("/"),
        "voice": os.getenv("DUPLEX_VOICE_URL", "ws://127.0.0.1:8765").rstrip("/"),
        "depth": os.getenv("DUPLEX_DEPTH_URL", "ws://127.0.0.1:8094"),
    }[kind]


async def probe_depth():
    async with connect(service_url("depth"), open_timeout=2, close_timeout=1, proxy=None) as ws:
        return json.loads(await ws.recv()).get("protocol") == DEPTH_PROTOCOL


async def probe_nav():
    async with connect(service_url("nav"), open_timeout=2, close_timeout=1, proxy=None) as ws:
        await ws.send(json.dumps({"action": "login", "data": {"clientId": "console-health"}}))
        data = json.loads(await ws.recv())["data"]
        return data["rc"] == 0 and data["task"] == "vlnce" and data["waypoint_dt_s"] > 0


async def probe_http(kind, activity=None):
    async with httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
        if kind == "vision":
            res = await client.get(service_url(kind) + "/models")
            res.raise_for_status()
            return any(
                v["id"] == os.getenv("DUPLEX_VISION_MODEL", "duplex-vision") for v in res.json()["data"]
            )
        res = await client.get(service_url(kind).replace("ws", "http", 1) + "/status")
        res.raise_for_status()
        status = res.json()
        if activity is not None:
            activity[kind] = (
                bool(status.get("active"))
                if kind == "recognizer"
                else bool(status.get("capacity") and status.get("active_sessions", 0) >= status["capacity"])
            )
        if kind == "recognizer":
            return status.get("ready") and status.get("model") == "Qwen3-ASR-1.7B"
        return (
            status.get("ready")
            and status.get("user_asr")
            and status.get("capacity", 0) > 0
            and not status.get("draining")
        )


async def probe_gpu():
    proc = await asyncio.create_subprocess_exec(
        "nvidia-smi",
        "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
        "--format=csv,noheader,nounits",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await proc.communicate()
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    gpus = []
    for line in out.decode().splitlines():
        i, name, used, total, percent = (s.strip() for s in line.split(","))
        gpus.append(
            dict(index=int(i), name=name, used_mb=int(used), total_mb=int(total), percent=int(percent))
        )
    return gpus


def sdk_ready():
    idx = catalog()
    doc = load(LOCAL / "doctor.json", {})
    return (
        doc.get("verified")
        and doc.get("fingerprint") == idx["fingerprint"]
        and idx.get("sdk_list_verified")
        and os.getenv("OMNI_KIT_ACCEPT_EULA") == "YES"
        and os.getenv("ACCEPT_EULA") == "Y"
        and os.access(os.path.join(os.getenv("ISAAC_SIM_PATH", ""), "python.sh"), os.X_OK)
    )


class Health:
    def __init__(self, gpus: list[int]):
        self.gpus = gpus
        self.cached = None
        self.checked = -1e9
        self.lock = asyncio.Lock()

    async def check(self, *, refresh=False):
        async with self.lock:
            if self.cached and time.monotonic() - self.checked < (1 if refresh else 5):
                return self.cached
            activity = {}
            calls = {
                "gpu": probe_gpu(),
                "nav": probe_nav(),
                "voice": probe_http("voice", activity),
                "recognizer": probe_http("recognizer", activity),
                "vision": probe_http("vision"),
                "depth": probe_depth(),
                "sdk": asyncio.to_thread(sdk_ready),
            }
            results = await asyncio.gather(
                *(asyncio.wait_for(call, 3) for call in calls.values()), return_exceptions=True
            )
            services, details, gpus = {}, {}, []
            for kind, value in zip(calls, results, strict=True):
                if isinstance(value, BaseException):
                    services[kind] = False
                    details[kind] = type(value).__name__
                    continue
                if kind == "gpu":
                    gpus = value
                    value = bool(self.gpus) and set(self.gpus) <= set(g["index"] for g in gpus)
                services[kind] = bool(value)
                if not value:
                    details[kind] = "未就绪"
                elif activity.get(kind):
                    details[kind] = "使用中"
            idx = catalog()
            self.cached = dict(
                protocol=PROTOCOL,
                services=services,
                audio_busy=any(activity.values()),
                details=details,
                gpus=gpus,
                sim_gpus=self.gpus,
                release=idx["release"],
                fingerprint=idx["fingerprint"],
                server_time_ms=time.time_ns() // 1_000_000,
            )
            self.checked = time.monotonic()
            return self.cached


def required(spec: RunSpec):
    if spec.mode == Mode.DEBUG:
        return []
    components = ["gpu", "sdk", "nav"]
    if spec.mode == Mode.LAB or spec.policy_profile in (Profile.DUPLEX, Profile.SPATIAL):
        components.append("vision")
    if spec.policy_profile == Profile.SPATIAL:
        components.append("depth")
    return components
