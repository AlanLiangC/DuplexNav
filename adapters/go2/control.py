"""Orin-only control. Distances are metres, headings are radians, +Y is left.

The cloud never supplies velocities or a clock. The source pose and acquisition
time are looked up in a short local history shared with the camera sender.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from typing import Optional

from adapters.go2.velocity import Limits, Velocity, VelocityGate

LINK_TTL = 0.40
FRAME_TTL = 0.85
STATE_TTL = 0.25
SCAN_TTL = 0.35
BUTTON_TTL = 0.20
SECTORS = 36
MCF_FREEWALK = 100
STANDARD_MODES = (0, 1, 3)  # Default stand, balance stand, locomotion.
TURN_RADIUS_M = 0.05
ALIGN_RAD = 0.42


@dataclass(frozen=True)
class Safety:
    speed_m_s: float = 0.08
    yaw_rad_s: float = 0.18
    controller: str = "auto"
    mode: Optional[int] = None

    @classmethod
    def from_config(cls, config):
        # Older installs also stored a radio mask and a LiDAR clearance here.
        values = (config or {}).get("safety") or {}
        options = ("speed_m_s", "yaw_rad_s", "controller", "mode")
        return cls(**{k: values[k] for k in options if k in values})

    @property
    def supports_mcf(self):
        return self.controller != "standard" and self.mode in (None, MCF_FREEWALK)

    def __post_init__(self):
        if not (
            self.controller in ("auto", "standard", "mcf")
            and (self.mode is None or type(self.mode) is int and 0 <= self.mode <= 255)
            and (self.controller != "mcf" or self.mode in (None, MCF_FREEWALK))
            and type(self.speed_m_s) in (int, float)
            and type(self.yaw_rad_s) in (int, float)
            and 0 < self.speed_m_s <= 0.15
            and 0 < self.yaw_rad_s <= 0.35
        ):
            raise ValueError("invalid local motion settings")

    def accepts_state(self, state, mcf_checked_at, now):
        if not all(map(math.isfinite, state["pose"] + state["speed"])):
            return False
        if self.controller != "mcf" and state["error"] == 0:
            return state["mode"] in STANDARD_MODES if self.mode is None else state["mode"] == self.mode
        # Only interpret the MCF field mapping with a fresh, read-only CheckMode reply.
        return (
            self.supports_mcf
            and 0 <= now - mcf_checked_at < LINK_TTL
            and state["mode"] == 0
            and state["error"] == MCF_FREEWALK
        )


def wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


def initial_turn(points):
    """Recognize a stationary yaw sequence before the first forward leg."""
    first = next((i for i, p in enumerate(points) if math.hypot(*p[:2]) >= TURN_RADIUS_M), len(points))
    if first < 2 or first == len(points):
        return None
    x0, y0, yaw = points[first - 1]
    if abs(yaw) <= ALIGN_RAD:
        return None
    # A mixed plan may authorize only its initial rotation. Never infer a
    # U-turn from a waypoint behind the camera or follow an inconsistent leg.
    if abs(yaw) > math.pi / 2:
        return 0.0
    previous = 0.0
    for _, _, heading in points[:first]:
        if (heading - previous) * yaw < 0:
            return 0.0
        previous = heading
    x, y, heading = points[first]
    bearing = math.atan2(y - y0, x - x0)
    if abs(wrap(heading - yaw)) > ALIGN_RAD or abs(wrap(bearing - yaw)) > ALIGN_RAD:
        return 0.0
    return yaw


def follow(points, origin, pose, limits):
    """One local look-ahead, re-expressed using measured displacement since exposure."""
    if (
        not points
        or len(points) > 32
        or any(
            len(p) != 3
            or any(type(x) not in (float, int) or not math.isfinite(x) for x in p)
            or math.hypot(*p[:2]) > 3
            or abs(p[2]) > math.pi
            for p in points
        )
    ):
        raise ValueError("invalid trajectory")
    dx, dy, a = pose[0] - origin[0], pose[1] - origin[1], origin[2]
    da = wrap(pose[2] - a)
    if math.hypot(dx, dy) > 0.20 or abs(da) > 0.40:
        raise ValueError("pose discontinuity")
    yaw = initial_turn(points)
    if yaw is not None:
        if not yaw or math.hypot(dx, dy) >= TURN_RADIUS_M:
            return Velocity()
        return Velocity(0.0, max(-limits.yaw_rad_s, min(limits.yaw_rad_s, 1.3 * (yaw - da))))
    x, y, heading = next((p for p in points if math.hypot(*p[:2]) >= 0.18), points[-1])
    x -= dx * math.cos(a) + dy * math.sin(a)
    y -= -dx * math.sin(a) + dy * math.cos(a)
    distance = math.hypot(x, y)
    turn = max(math.hypot(*p[:2]) for p in points) < TURN_RADIUS_M
    angle = wrap((heading if turn else math.atan2(y, x)) - da)
    # Do not drive backwards, strafe, or treat a reverse trajectory as a U-turn.
    if not turn and (distance < 0.045 or abs(angle) > math.pi / 2):
        return Velocity()
    speed = 0.0 if turn or abs(angle) > ALIGN_RAD else min(limits.speed_m_s, distance * 0.7)
    return Velocity(speed, max(-limits.yaw_rad_s, min(limits.yaw_rad_s, 1.3 * angle)))


class LocalControl:
    """Exactly one timer may publish. A trip is latched until this agent is restarted."""

    def __init__(self, settings=None, motor=None, *, clock=time.monotonic):
        if (settings is None) != (motor is None):
            raise ValueError("motor requires local settings")
        self.clock = clock
        self.settings, self.motor = settings, motor
        self.lock = threading.RLock()
        self.frames = deque(maxlen=24)
        self.revision = self.ack = 0
        self.last_rx = self.last_camera = -math.inf
        self.mcf_checked_at = -math.inf
        self.avoidance = None  # Portal sessions install a (reported state, query start) pair.
        self.state = self.scan = self.remote = None
        self.active = self.armed = False
        self.trip = ""
        self.plan = None
        self.output = Velocity()
        self.receipt = "idle"
        self.gate = None
        if motor is not None:
            self.gate = VelocityGate(
                self.publish, Limits(settings.speed_m_s, settings.yaw_rad_s, 0.14), clock=clock
            )

    def publish(self, velocity):
        if velocity == Velocity():
            code = self.motor.StopMove()
        else:
            code = self.motor.Move(velocity.forward_m_s, 0.0, velocity.yaw_rad_s)
        if code != 0:
            raise RuntimeError("SDK2 motion request failed")
        self.output = velocity

    def record_mcf(self, checked_at):
        with self.lock:
            # After identification, a changed mode code cannot silently fall
            # back to the standard firmware interpretation of the same fields.
            if self.settings.controller == "auto" and math.isfinite(checked_at):
                self.settings = replace(self.settings, controller="mcf")
            self.mcf_checked_at = checked_at

    def block(self):
        now = self.clock()
        if self.trip:
            return self.trip
        if not self.settings:
            return "readonly"
        report = self.avoidance
        if report is not None:
            on, checked = report
            if not 0 <= now - checked < LINK_TTL or on is None:
                return "avoidance_unknown"
            if on is not True:
                return "avoidance_off"
        s = self.state
        if not s or not 0 <= now - s["t"] < STATE_TTL:
            return "state"
        if not self.settings.accepts_state(s, self.mcf_checked_at, now):
            return "posture"
        if not 0 <= now - self.last_camera < LINK_TTL:
            return "camera"
        return ""

    def remember(self, seq, captured, pose):
        with self.lock:
            self.last_camera = captured
            self.frames.append((seq, self.revision, captured, pose))

    def stop(self, fault=""):
        with self.lock:
            if fault:
                self.trip = self.trip or fault
            self.plan = None
            self.active = False
            if self.armed:
                self.armed = False
                self.receipt = "halt"
                try:
                    self.gate.disarm()
                except Exception:
                    self.trip = "sdk"
                    self.receipt = "error"

    def receive(self, msg, seq):
        with self.lock:
            revision = msg["revision"]
            if (
                type(revision) is not int
                or revision < self.revision
                or type(msg["seq"]) is not int
                or msg["seq"] != seq
                or type(msg["run"]) is not bool
            ):
                self.stop("protocol")
                raise ValueError("stale control envelope")
            now = self.clock()
            if self.active and now - self.last_rx >= LINK_TTL:
                self.stop("link")
            self.last_rx = now
            if revision != self.revision or not msg["run"]:
                self.stop()
                self.revision = revision
            if not msg["run"] or self.trip:
                return
            proposal = msg.get("plan")
            if not proposal:
                return
            source = proposal["source"]
            if type(source) is not int or not 0 < source <= seq:
                self.stop("protocol")
                raise ValueError("invalid source frame")
            if source <= self.ack:
                return
            sample = next((f for f in self.frames if f[0] == source and f[1] == revision), None)
            if not sample or not 0 <= now - sample[2] < FRAME_TTL:
                self.ack, self.receipt = source, "expired"
                if self.gate:
                    self.stop("expired")
                return
            self.ack = source
            if not self.gate:
                self.receipt = "preview"
                return
            if not isinstance(proposal.get("points"), list) or len(proposal["points"]) != 10:
                self.stop("trajectory")
                return
            reason = self.block()
            if reason or sample[3] is None:
                self.stop(reason or "state")
                return
            self.plan = (sample[2], sample[3], proposal["points"])
            self.active = True
            self.receipt = "queued"

    def tick(self):
        with self.lock:
            if not self.active:
                return
            try:
                now = self.clock()
                reason = self.block()
                if now - self.last_rx >= LINK_TTL:
                    reason = "link"
                elif now - self.plan[0] >= FRAME_TTL:
                    reason = "expired"
                if reason:
                    self.stop(reason)
                    return
                try:
                    command = follow(self.plan[2], self.plan[1], self.state["pose"], self.settings)
                except (TypeError, ValueError, OverflowError):
                    self.stop("trajectory")
                    return
                if command == Velocity():
                    self.stop("trajectory")
                    return
                if not self.armed:
                    self.token = self.gate.arm()
                    self.armed = True
                    return  # arming itself submits only a stop
                if not self.gate.offer(self.token, command, now) or not self.gate.tick():
                    self.stop("timer")
                    return
                self.receipt = "sent"
            except Exception:
                self.stop("sdk")
                # A failed publication may have revoked the publisher's lease.
                try:
                    self.publish(Velocity())
                except Exception:
                    self.receipt = "error"

    def telemetry(self):
        with self.lock:
            now = self.clock()
            state, scan = self.state, self.scan
            return dict(
                pose=state["pose"] if state else None,
                speed=state["speed"] if state else None,
                mode=state["mode"] if state else None,
                state_age=round(max(0, now - state["t"]), 3) if state else None,
                ranges=scan["ranges"] if scan else [],
                scan_age=round(max(0, now - scan["t"]), 3) if scan else None,
                calibrated=bool(scan and scan["valid"]),
                frame_id=scan["frame"] if scan else "",
                keys=self.remote[1] if self.remote and now - self.remote[0] < BUTTON_TTL else None,
                block=self.block(),
                trip=self.trip,
                ack=self.ack,
                receipt=self.receipt,
                output=[self.output.forward_m_s, self.output.yaw_rad_s],
            )
