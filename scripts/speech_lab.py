"""Replay pre-recorded mono PCM through the same live gateway as the browser.

Use a local gateway only. A timed recording substitutes for a microphone here,
never for ASR. Neither the transcript nor the expected intent is sent as control.
No speaker is attached, so all playback markers are acknowledged as unheard.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import time
import wave
from pathlib import Path
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from brain.amphion import MIC_BYTES
from contracts.messages import PROTOCOL, RunSpec
from evaluation.runner import COMPLETE, LOCAL, now
from gateway.access import COOKIE
from gateway.local_client import verify_instance
from memory.journal import load, save


def prepare(directory, protocol):
    table = load(directory / "index.json")["utterances"]
    program = []
    for row in protocol:
        name = row["command"]["event_id"]
        clip = table[name]
        if clip["text"] != row["command"]["text"] or clip["intent"] != row["expect"]:
            raise ValueError(f"recording does not match protocol: {name}")
        file = directory / clip["filename"]
        if file.resolve().parent != directory.resolve():
            raise ValueError("recording must be inside the input directory")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        if digest != clip["sha256"]:
            raise ValueError(f"recording checksum mismatch: {name}")
        with wave.open(str(file)) as audio:
            if (audio.getnchannels(), audio.getframerate(), audio.getsampwidth()) != (1, 16000, 2):
                raise ValueError("expected mono PCM16 at 16000 Hz")
            packets = []
            while data := audio.readframes(MIC_BYTES // 2):
                packets.append(data.ljust(MIC_BYTES, b"\0"))
            if not 1 <= len(packets) <= 175:
                raise ValueError("each recording must be 0.08 to 14 seconds")
        program.append((row, packets, digest))
    return program


class RecordedInput:
    """A monotonic 80 ms mic clock, with silence between utterances."""

    def __init__(self, url, headers, tab, n, out, path, program):
        self.url, self.headers, self.tab, self.n = url, headers, tab, n
        self.report, self.path, self.program = out, path, program
        self.boundaries = []
        self.last_seq = 0
        self.actor = None
        self.live = False

    def event(self, kind, **data):
        stamp = time.monotonic_ns()
        self.report["client_events"].append({"kind": kind, "client_ns": stamp, **data})
        if kind != "audio.end":
            print(f"#{self.n} {kind}", data, flush=True)
        save(self.path, self.report)

    def socket(self, suffix):
        return connect(
            self.url + suffix,
            **self.headers,
            proxy=None,
            compression=None,
            max_size=4 * 1024**2,
            open_timeout=8,
            close_timeout=2,
        )

    async def listen(self, sock):
        async for message in sock:
            if isinstance(message, bytes):
                self.report["received_samples"] += len(message) // 2
                continue
            value = json.loads(message)
            kind = value["type"]
            if kind == "audio.end":
                await sock.send(json.dumps({"type": "playback.drained", "id": value["id"], "heard": False}))
            if kind in {
                "error",
                "speech.begin",
                "speech.rejected",
                "speech.ignored",
                "queued",
                "audio.end",
                "reply.text",
            } or (kind == "user.text" and value.get("final")):
                self.event(kind, **{k: v for k, v in value.items() if k != "type"})

    async def transmit(self, sock):
        start = time.monotonic()
        silence = bytes(MIC_BYTES)
        sent = 0
        worst = 0.0

        def eligible(row):
            # The offset is a lower bound. Overlapping clips are serialized.
            k = row["after_action"]
            if len(self.boundaries) < k:
                return False
            return time.monotonic() >= self.boundaries[k - 1] + row["offset_ms"] / 1000

        async def put(payload):
            nonlocal sent, worst
            target = start + sent * 0.08
            await asyncio.sleep(max(0, target - time.monotonic()))
            late = time.monotonic() - target
            if late > 0.80:
                raise TimeoutError("recording clock fell behind by more than 800 ms")
            worst = max(worst, late)
            await sock.send(payload)
            sent += 1

        try:
            for _ in range(6):
                await put(silence)
            for row, packets, digest in self.program:
                while not eligible(row):
                    await put(silence)
                key = row["command"]["event_id"]
                self.event("clip.start", name=key, after=len(self.boundaries), frame=sent, sha256=digest)
                for packet in packets:
                    await put(packet)
                self.event("clip.end", name=key, frame=sent)
                for _ in range(33):
                    await put(silence)
            for _ in range(105):
                await put(silence)
            await sock.send(json.dumps({"type": "session.end"}))
        finally:
            self.report.update(sent_packets=sent, max_lag_ms=round(worst * 1e3, 2))
            save(self.path, self.report)

    async def voice(self):
        try:
            async with self.socket("/audio") as sock:
                await sock.send(json.dumps(dict(type="hello", tab=self.tab)))
                hello = json.loads(await asyncio.wait_for(sock.recv(), 45))
                if hello.get("type") != "session.ready":
                    raise RuntimeError(hello.get("message", "microphone unavailable"))
                self.event("session.ready", asr=hello.get("review_model"), model=hello.get("model"))
                reader = asyncio.create_task(self.listen(sock))
                try:
                    await self.transmit(sock)
                    await asyncio.wait_for(reader, 5)
                finally:
                    reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)
        except ConnectionClosed:
            self.event("audio.closed")
        except Exception as exc:
            self.event("audio.error", reason=str(exc)[:180])

    async def run(self):
        async with self.socket("/events") as control:
            await control.send(json.dumps(dict(type="hello", tab=self.tab, number=self.n)))

            async def heartbeat():
                while True:
                    await asyncio.sleep(3)
                    await control.send('{"type":"heartbeat"}')

            keep = asyncio.create_task(heartbeat())
            try:
                async for packet in control:
                    msg = json.loads(packet)
                    kind = msg["type"]
                    if kind == "snapshot":
                        snap = msg["data"]
                        if snap["run"]["status"] in COMPLETE:
                            break
                        if not msg["control"]:
                            raise RuntimeError("controller lease lost")
                        if snap["state"] and self.actor is None:
                            self.actor = asyncio.create_task(self.voice())
                    elif kind == "events":
                        for e in msg["events"]:
                            if e["seq"] <= self.last_seq:
                                continue
                            self.last_seq = e["seq"]
                            if e["kind"] == "action.submitted":
                                self.boundaries.append(time.monotonic())
                            elif e["kind"] in {"command.accepted", "command.rejected"}:
                                p = e["payload"]
                                self.event(
                                    e["kind"], event_id=p["event_id"], intent=p.get("intent"), seq=e["seq"]
                                )
                    elif kind in {"done", "error"}:
                        self.event(kind)
                        break
            finally:
                tasks = [t for t in (keep, self.actor) if t]
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


async def run(args):
    args.out.mkdir(parents=True, exist_ok=False)
    origin = f"http://127.0.0.1:{args.port}"
    tab = uuid4().hex
    async with httpx.AsyncClient(
        base_url=origin + "/v1/",
        headers={"X-Duplex-Tab": tab, "X-Duplex-Client": "cli"},
        trust_env=False,
        timeout=15,
    ) as api:
        key = await verify_instance(api, LOCAL)
        (await api.post("login", json={"key": key})).raise_for_status()
        health = (await api.get("health")).raise_for_status().json()
        if health["protocol"] != PROTOCOL or not all(
            health["services"].get(name) for name in ("nav", "voice", "recognizer", "vision", "sdk", "gpu")
        ):
            raise RuntimeError(f"check services: {health['services']}")
        headers = dict(origin=origin, additional_headers={"Cookie": f"{COOKIE}={api.cookies[COOKIE]}"})
        try:
            for n in args.episodes:
                path = args.out / f"{n}.json"
                plan = load(args.protocol / f"{n}.json")
                program = prepare(args.input, plan)
                spec = RunSpec(mode="duplex_lab", policy_profile="duplex", episode_ids=[n])
                res = await api.post("runs", json=spec.model_dump(mode="json"))
                info = res.raise_for_status().json()
                rid = info["run_id"]
                record = dict(
                    number=n,
                    run_id=rid,
                    started_utc=now(),
                    source="pre-recorded PCM input",
                    protocol=plan,
                    client_events=[],
                    received_samples=0,
                )
                save(path, record)
                print(n, rid, flush=True)
                client = RecordedInput(
                    f"ws://127.0.0.1:{args.port}/v1/runs/{rid}", headers, tab, n, record, path, program
                )
                async with asyncio.timeout(2700):
                    await client.run()
                    while True:
                        snap = (await api.get(f"runs/{rid}")).raise_for_status().json()
                        if snap["run"]["status"] in COMPLETE:
                            break
                        await asyncio.sleep(1)
                summary = snap.get("summary") or {}
                record.update(
                    completed_utc=now(),
                    status=snap["run"]["status"],
                    reason=summary.get("reason"),
                    success=summary.get("success"),
                    earned=summary.get("earned"),
                    possible=summary.get("possible"),
                )
                save(path, record)
                print(
                    n,
                    rid,
                    record["status"],
                    record["reason"],
                    record["earned"],
                    "/",
                    record["possible"],
                    flush=True,
                )
        finally:
            await api.post("logout")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(os.getenv("DUPLEX_PORT", "7861")))
    parser.add_argument("--input", type=Path, default=Path("artifacts/verification/paired_pcm"))
    parser.add_argument("--protocol", type=Path, default=Path("configs/interventions"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/verification/paired_replay"))
    parser.add_argument("--episodes", type=int, nargs="+", default=[235, 288, 341, 365, 370])
    asyncio.run(run(parser.parse_args()))
