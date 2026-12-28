"""Stateful LightNav VLN-CE client. A WebSocket owns exactly one visual history."""

from __future__ import annotations

import base64
import json
import math
import os
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from nav.xvi_action import Point, finite_points


class ProtocolError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Frame:
    observation_id: str
    step_id: int
    sim_time_s: float
    jpeg: bytes = field(repr=False)
    pitch_deg: float | None = None
    previous_status: str | None = None

    @classmethod
    def decode(cls, obs: dict, decoder: Callable[[dict], bytes]) -> Frame:
        head = obs.get("head") or {}
        stamp = float(obs.get("timestamp_s", obs["step_id"] / 50))
        if not math.isfinite(stamp) or stamp < 0 or not obs["observation_id"]:
            raise ValueError("invalid SDK frame")
        pitch = head.get("pitch_deg")
        return cls(
            str(obs["observation_id"]),
            int(obs["step_id"]),
            stamp,
            decoder(obs),
            None if pitch is None else float(pitch),
            obs.get("previous_action_status"),
        )


@dataclass(frozen=True, slots=True)
class Prediction:
    stop: bool
    points: tuple[Point, ...]
    latency_ms: float
    seq: int
    server_ms: float | None = None
    visible: bool | None = None
    pointing: dict | None = None
    timings_ms: dict | None = None


class Navigator:
    def __init__(
        self,
        endpoint: str | None = None,
        *,
        camera: str = "fisheye",
        timeout: float = 45,
        connect_fn=connect,
        history: int = 32,
    ):
        self.url = endpoint or os.getenv("LIGHTNAV_URL", "ws://127.0.0.1:8050")
        self.camera = camera
        self.timeout = timeout
        self.connect_fn = connect_fn
        self.ws = None
        self.session_id = ""
        self.instruction = ""
        self.dt = 0.1
        self.seq = 0
        self.reconnects = 0
        self.last_t: float | None = None
        self.last_id: str | None = None
        self.history: deque[Frame] = deque(maxlen=history)

    def _rpc(self, action: str, data: dict) -> dict[str, Any]:
        self.ws.send(json.dumps({"action": action, "data": data}, ensure_ascii=False, allow_nan=False))
        msg = json.loads(self.ws.recv(timeout=self.timeout))
        out = msg.get("data")
        if msg.get("action") != action or not isinstance(out, dict) or out.get("rc") != 0:
            raise ProtocolError(f"{action} failed: {str(out)[:240]}")
        if "seq" in data and out.get("seq") != data["seq"]:
            raise ProtocolError(f"{action}: response seq mismatch")
        return out

    def _open(self):
        self.close()
        self.ws = self.connect_fn(
            self.url, open_timeout=8, close_timeout=2, max_size=64 * 1024**2, proxy=None
        )
        try:
            metadata = self._rpc("login", {"clientId": self.session_id})
            dt = metadata.get("waypoint_dt_s")
            if metadata.get("task") != "vlnce" or type(dt) not in (int, float) or not 0 < dt <= 5:
                raise ProtocolError("expected VLN-CE and a valid waypoint_dt_s")
            self.dt = dt
            self._rpc("reset", {"camera": self.camera})
            self.seq = 0
        except Exception:
            self.close()
            raise

    def reset(self, session_id: str, instruction: str):
        if not instruction.strip():
            raise ValueError("VLN requires a nonempty instruction")
        self.history.clear()
        self.last_t = self.last_id = None
        self.session_id, self.instruction = session_id, instruction
        self._open()

    def close(self):
        if self.ws is not None:
            ws, self.ws = self.ws, None
            ws.close()

    def _send(self, frame: Frame, instruction: str) -> dict:
        self.seq += 1
        # Explicit allowlist. Even unknown nested SDK fields cannot cross this boundary.
        return self._rpc(
            "next",
            {
                "seq": self.seq,
                "instruction": instruction,
                "image": base64.b64encode(frame.jpeg).decode("ascii"),
            },
        )

    def _next(self, frame: Frame, instruction: str) -> dict:
        if not self.instruction:
            raise ProtocolError("reset required")
        if self.last_t is not None and (
            frame.sim_time_s < self.last_t or frame.observation_id == self.last_id
        ):
            raise ProtocolError("duplicate or out-of-order decision frame")
        try:
            if not self.ws:
                raise ConnectionError("closed")
            data = self._send(frame, instruction)
        except (ConnectionClosed, OSError, TimeoutError):
            # A lost response may already have advanced the server. Rebuild on a new
            # socket, with only prior *observations*, never queued actions.
            self.reconnects += 1
            self._open()
            for prior in self.history:
                self._send(prior, "")
            data = self._send(frame, instruction)
        self.history.append(frame)
        self.last_t, self.last_id = frame.sim_time_s, frame.observation_id
        return data

    def buffer(self, frame: Frame) -> bool:
        if self.last_t is not None and frame.sim_time_s < self.last_t + self.dt - 1e-5:
            return False
        self._next(frame, "")
        return True

    def predict(self, frame: Frame, *, point_goal: tuple[float, float] | None = None) -> Prediction:
        # PointNav uses the same VLN-CE socket, with the current robot-relative goal on every frame.
        instruction = self.instruction if point_goal is None else point_prompt(*point_goal)
        start = time.monotonic()
        data = self._next(frame, instruction)
        rows = (data.get("actions") or {}).get("actions")
        if type(data.get("stop")) is not bool or not isinstance(rows, list) or not rows:
            raise ProtocolError("missing stop or actions.actions")
        if "waypoint_dt_s" in data and not math.isclose(data["waypoint_dt_s"], self.dt):
            raise ProtocolError("waypoint_dt_s changed within a session")
        return Prediction(
            data["stop"],
            tuple(finite_points(rows)),
            1000 * (time.monotonic() - start),
            self.seq,
            data.get("latency_ms"),
            data.get("visible"),
            data.get("pointing"),
            data.get("timings_ms"),
        )


def point_prompt(forward: float, left: float) -> str:
    if not (math.isfinite(forward) and math.isfinite(left)):
        raise ValueError("non-finite PointNav goal")
    return f"Go to the point [{forward:.2f}, {left:.2f}, 0.00]."
