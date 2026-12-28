"""A separate ROS 2 velocity boundary for future lab hardware tests.

Only planar velocities and times from one monotonic clock are accepted. No
simulator action or web request can be passed through this adapter. No robot,
topic, credential, node or timer is created at import time. A real integration
must provide independent motor-side stopping, sensing and supervision.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class Velocity:
    forward_m_s: float = 0.0
    yaw_rad_s: float = 0.0


@dataclass(frozen=True)
class Limits:
    forward_m_s: float
    yaw_rad_s: float
    max_age_s: float
    moving_yaw_rad_s: Optional[float] = None

    def __post_init__(self):
        if any(not math.isfinite(v) or v <= 0 for v in (self.forward_m_s, self.yaw_rad_s, self.max_age_s)):
            raise ValueError("positive finite limits must be chosen for a specific platform")
        if self.moving_yaw_rad_s is not None and not 0 < self.moving_yaw_rad_s <= self.yaw_rad_s:
            raise ValueError("moving yaw limit must be positive and within the yaw limit")


class VelocityGate:
    """A local publisher lease. Expiry revokes the entire generation."""

    def __init__(self, publish: Callable[[Velocity], None], limits: Limits, *, clock=time.monotonic):
        self._publish = publish
        self.limits = limits
        self._clock = clock
        self._lock = threading.Lock()
        self._generation = 0
        self._active = False
        self._last = -math.inf
        self._expires = -math.inf
        self._command = Velocity()

    def arm(self):
        with self._lock:
            self._stop()
            now = self._clock()
            self._active = True
            self._last = now
            self._expires = now + self.limits.max_age_s
            return self._generation

    def _stop(self):
        self._generation += 1
        self._active = False
        self._command = Velocity()
        self._publish(self._command)

    def disarm(self):
        with self._lock:
            self._stop()

    def _valid(self):
        if self._active and self._clock() < self._expires:
            return True
        if self._active:
            self._stop()
        return False

    def offer(self, generation: int, velocity: Velocity, measured_at: float):
        with self._lock:
            if not self._valid() or generation != self._generation:
                return False
            if not isinstance(velocity, Velocity):
                self._stop()
                raise TypeError("requires a velocity, not an SDK trajectory")
            yaw_limit = self.limits.yaw_rad_s
            if velocity.forward_m_s > 0 and self.limits.moving_yaw_rad_s is not None:
                yaw_limit = self.limits.moving_yaw_rad_s
            if (
                not all(math.isfinite(v) for v in (velocity.forward_m_s, velocity.yaw_rad_s, measured_at))
                or not 0 <= velocity.forward_m_s <= self.limits.forward_m_s
                or abs(velocity.yaw_rad_s) > yaw_limit
                or measured_at > self._clock()
            ):
                self._stop()
                return False
            if measured_at <= self._last or self._clock() - measured_at >= self.limits.max_age_s:
                return False
            self._last = measured_at
            self._command = velocity
            self._expires = measured_at + self.limits.max_age_s
            return True

    def tick(self):
        """Called independently of model inference by the caller's timer."""
        with self._lock:
            if not self._valid():
                return False
            try:
                self._publish(self._command)
            except Exception:
                self._active = False
                self._generation += 1
                self._command = Velocity()
                raise
            return True


def ros2_sink(publisher, message_factory=None):
    """Adapt a caller-owned Twist publisher. No connection is opened here."""
    if message_factory is None:
        from geometry_msgs.msg import Twist

        message_factory = Twist

    def send(v: Velocity):
        msg = message_factory()
        msg.linear.x = float(v.forward_m_s)
        msg.angular.z = float(v.yaw_rad_s)
        publisher.publish(msg)

    return send
