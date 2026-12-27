"""Read-only SDK video. Audio is an independent cancellable PCM connection."""

from __future__ import annotations

import asyncio
import fractions
import time
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.mediastreams import MediaStreamError
from av import VideoFrame
from fastapi import HTTPException
from pydantic import Field

from contracts.messages import StrictModel
from memory.journal import load


class Offer(StrictModel):
    type: Literal["offer"]
    sdp: str = Field(min_length=50, max_length=40000)
    number: int = Field(ge=1, le=400)


def decode(file):
    frame = cv2.imdecode(np.frombuffer(file.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise MediaStreamError
    return VideoFrame.from_ndarray(frame, format="bgr24")


class PublicVideo(VideoStreamTrack):
    def __init__(self, root: Path, attempt: Path):
        super().__init__()
        self.started = time.monotonic()
        self.last = 0.0
        self.last_mtime = 0
        self.path = attempt / "latest.jpg"
        self.root = root

    async def recv(self):
        while self.readyState == "live":
            await asyncio.sleep(max(0.02, self.last + 0.1 - time.monotonic()))
            if self.path.exists() and (stamp := self.path.stat().st_mtime_ns) > self.last_mtime:
                self.last_mtime = stamp
                frame = await asyncio.to_thread(decode, self.path)
                self.last = time.monotonic()
                frame.pts = round((self.last - self.started) * 90000)
                frame.time_base = fractions.Fraction(1, 90000)
                return frame
            if load(self.root / "status.json", {}).get("status") != "running":
                break
            await asyncio.sleep(0.08)
        self.stop()
        raise MediaStreamError


class Media:
    def __init__(self):
        self.peers = {}
        self.cleaners = set()

    async def shutdown(self):
        for job in self.cleaners.copy():
            job.cancel()
        await asyncio.gather(*(pc.close() for pc in list(self.peers)), return_exceptions=True)
        self.peers.clear()

    async def answer(self, offer: Offer, root: Path, path: Path, user: str, verify):
        if len(self.peers) >= 12 or list(self.peers.values()).count(user) >= 4:
            raise HTTPException(429, "媒体会话已满，使用图像流")
        if "m=video " not in offer.sdp or "m=application " in offer.sdp or "m=audio " in offer.sdp:
            raise HTTPException(422, "仅支持视频轨道")
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
        self.peers[pc] = user
        track = PublicVideo(root, path)

        @pc.on("connectionstatechange")
        async def changed():
            if pc.connectionState in {"failed", "closed"}:
                self.peers.pop(pc, None)
                track.stop()
                if pc.connectionState == "failed":
                    await pc.close()

        async def lifetime():
            deadline = time.monotonic() + 12
            try:
                while pc in self.peers and verify() and track.readyState == "live":
                    if pc.connectionState != "connected" and time.monotonic() > deadline:
                        break
                    await asyncio.sleep(2)
            finally:
                self.peers.pop(pc, None)
                if pc.connectionState != "closed":
                    await pc.close()

        try:
            await pc.setRemoteDescription(RTCSessionDescription(sdp=offer.sdp, type="offer"))
            pc.addTrack(track)
            await pc.setLocalDescription(await pc.createAnswer())
            job = asyncio.create_task(lifetime())
            self.cleaners.add(job)
            job.add_done_callback(self.cleaners.discard)
            return {"type": pc.localDescription.type, "sdp": pc.localDescription.sdp}
        except Exception as exc:
            self.peers.pop(pc, None)
            await pc.close()
            raise HTTPException(422, "WebRTC 协商失败，将使用图像流") from exc
