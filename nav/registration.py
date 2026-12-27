"""Cross-check low-overlap steps by registering intermediate progress views."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from nav.geometry import (
    Estimate,
    Pose,
    correspondence,
    integrate,
    motion_prior,
    solve_motion,
    track_features,
)
from nav.xvi_action import wrap


def _combine(first: Pose, second: Pose, ratio: float = 0.5):
    return Pose(
        first.x + ratio * (second.x - first.x),
        first.y + ratio * (second.y - first.y),
        wrap(first.yaw + ratio * wrap(second.yaw - first.yaw)),
    )


def _valid(measurement):
    return bool(
        measurement.error_px is not None
        and measurement.error_px < 2.8
        and measurement.inliers >= 10
        and measurement.inliers >= 0.28 * measurement.matches
        and measurement.spread > 28
    )


def register_pair(a, b):
    left, right = correspondence(a, b)
    direct = solve_motion(a, b, left, right)
    inverse = solve_motion(b, a, right, left)
    if _valid(direct) and _valid(inverse):
        backward = inverse.delta.inverse()
        cycle = direct.delta.to(backward)
        if cycle.length < 0.21 and abs(cycle.yaw) < 0.09:
            return replace(direct, delta=_combine(direct.delta, backward), method="bidirectional")
    options = []
    if direct.reliable:
        options.append(direct)
    if inverse.reliable:
        options.append(replace(inverse, delta=inverse.delta.inverse()))
    # Different matching mechanism for blurred or nearly textureless walls.
    for src, dst in [(a, b), (b, a)]:
        flow = track_features(src, dst, [])
        if not _valid(flow):
            continue
        if src is b:
            flow = replace(flow, delta=flow.delta.inverse())
        for candidate in options:
            cycle = candidate.delta.to(flow.delta)
            if cycle.length < 0.20 and abs(cycle.yaw) < 0.09:
                return replace(flow, delta=_combine(candidate.delta, flow.delta), method="paired_flow")
        options.append(flow)
    if not options:
        return None
    reliable = max(options, key=lambda e: min(50, e.inliers) * min(e.spread, 95) / (1 + e.error_px))
    if reliable.inliers >= 22 and reliable.spread > 49 and reliable.inliers >= 0.55 * reliable.matches:
        return reliable
    return None


def progress_chain(a, b, history, depth):
    """Use up to seven intermediate timeline samples, never future images."""
    if not history:
        return None
    indices = np.unique(np.rint(np.linspace(0, len(history) - 1, min(len(history), 7))).astype(int))
    image = a
    accumulated = Pose()
    inliers = matches = 0
    maximum = 0.0
    for key in [*indices, None]:
        if key is None:
            following = b
        else:
            frame = history[int(key)]
            if frame.pitch_deg is None:
                frame = replace(frame, pitch_deg=(a.head_deg + b.head_deg) * 0.5)
            following = depth.estimate(frame)
        estimate = register_pair(image, following)
        if estimate is None:
            return None
        if estimate.delta.length > 0.68 or abs(estimate.delta.yaw) > 0.92:
            return None
        accumulated = accumulated.then(estimate.delta)
        inliers += estimate.inliers
        matches += estimate.matches
        maximum = max(maximum, estimate.error_px)
        image = following
    return Estimate(accumulated, matches, inliers, 0.0, maximum, "progress_pnp")


def refine(a, b, action, history, depth):
    direct = integrate(a, b, action, history)
    prior = motion_prior(action)
    if prior.length < 0.06 or (direct.method == "fused" and direct.inliers >= 22):
        return direct
    pair = register_pair(a, b)
    if pair is None or pair.method not in {"bidirectional", "paired_flow"}:
        chain = progress_chain(a, b, history, depth)
        if chain:
            pair = chain
    if not pair:
        return direct
    d = pair.delta
    deviation = wrap(d.yaw - prior.yaw)
    if abs(deviation) > 0.95 or d.length > prior.length + 0.32:
        return direct
    # Tangent controllers can rotate through a much larger angle than the
    # displacement bearing. Translation and yaw need separate confidence.
    # Body contact can reverse the displacement. For low-parallax pairs,
    # limit that correction to cancelling a blocked request.
    if prior.length > 0.16 and d.length > 0.12 and abs(wrap(d.bearing - prior.bearing)) > 1.4:
        if pair.method not in {"bidirectional", "paired_flow", "progress_pnp"}:
            return direct
        weight = (
            0.9
            if d.length >= 0.29 and pair.method != "progress_pnp"
            else prior.length / (prior.length + d.length)
        )
    else:
        weight = 0.8 if d.length < prior.length * 0.55 else 0.5
    delta = replace(_combine(prior, d, weight), yaw=wrap(prior.yaw + deviation * 0.93))
    return replace(pair, delta=delta)
