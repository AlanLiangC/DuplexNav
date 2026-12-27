"""Convert LightNav source-relative cumulative poses to a single bounded XVI command."""

import math
from collections.abc import Iterable, Sequence

from xvinavbench_client import BenchmarkClient as B

Point = tuple[float, float, float]


class InvalidTrajectory(ValueError):
    """No safe command was decoded. A failed prediction must never count as STOP."""


def wrap(yaw: float) -> float:
    return math.atan2(math.sin(yaw), math.cos(yaw))


def turn(yaw: float) -> dict:
    if not math.isfinite(yaw) or abs(yaw) < 1e-5:
        raise InvalidTrajectory("zero or non-finite turn")
    steps = max(1, min(18, int(abs(math.degrees(yaw)) / 5 + 0.5)))
    return B.turn(steps * (5 if yaw > 0 else -5))


def head_pitch(degrees: float) -> dict:
    if not math.isfinite(degrees):
        raise InvalidTrajectory("invalid pitch")
    return B.head_pitch(max(-36, min(25, degrees)))


def finite_points(rows: Iterable[Sequence[float]]) -> list[Point]:
    points = []
    for p in rows:
        if not isinstance(p, (tuple, list)) or len(p) != 3 or any(type(v) not in (int, float) for v in p):
            raise InvalidTrajectory("expected [forward_m,left_m,yaw_rad]")
        if all(map(math.isfinite, p)):
            points.append((float(p[0]), float(p[1]), wrap(p[2])))
    if not points:
        raise InvalidTrajectory("no usable waypoints")
    return points


def fit_prefix(rows: Iterable[Sequence[float]], arc_limit_m: float = 0.55) -> dict:
    """Truncate by polyline length, before the first meaningful change of direction.

    Use the predicted initial heading to disambiguate backing up from turning.
    The SDK follows the tangent for a walk. For a pure turn the native yaw is
    authoritative even if the model produced a small amount of translational noise.
    """
    if not 0.001 <= arc_limit_m <= 1:
        raise ValueError("arc_limit_m must be in [0.001, 1]")
    pts = finite_points(rows)
    extent = max(math.hypot(x, y) for x, y, _ in pts)
    yaw = pts[-1][2]
    if extent < 0.05 and abs(yaw) >= math.radians(2.5):
        return turn(yaw)
    if extent < 1e-4:
        raise InvalidTrajectory("stationary prediction without STOP")
    x, y, a = next((p for p in pts if math.hypot(*p[:2]) >= 0.05), pts[-1])
    # Do not interpret a sideways path as a valid strafe on G1+.
    reverse = x * math.cos(a) + y * math.sin(a) < -0.35 * math.hypot(x, y)
    angle = wrap(math.atan2(y, x) - (math.pi if reverse else 0))
    if abs(angle) > math.pi / 4:
        return turn(angle)
    remaining = arc_limit_m
    selected = []
    x0 = y0 = a0 = 0.0
    for x, y, a in pts:
        dx, dy = x - x0, y - y0
        length = math.hypot(dx, dy)
        if length < 1e-6:
            a0 = a
            continue
        longitudinal = (dx * math.cos(a0) + dy * math.sin(a0)) * (-1 if reverse else 1)
        if longitudinal < -max(0.002, 0.25 * length):
            if selected:
                break
            # Tiny samples at the beginning of a turn are mostly quantization noise.
            if length < 0.015:
                continue
            return turn(angle if abs(angle) > 1e-5 else math.atan2(dy, dx))
        fraction = min(1.0, remaining / length)
        selected.append([x0 + dx * fraction, y0 + dy * fraction, wrap(a0 + wrap(a - a0) * fraction)])
        remaining -= length
        if remaining < 1e-7 or len(selected) >= 256:
            break
        x0, y0, a0 = x, y, a
    if not selected or max(math.hypot(*p[:2]) for p in selected) < 1e-4:
        raise InvalidTrajectory("no executable prefix")
    return B.path(selected, reverse=reverse)
