"""Independent camera matches used to correct a drifting return trajectory."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nav.geometry import Estimate, Ground, Pose, relative_pose

if TYPE_CHECKING:
    from nav.trail import View


@dataclass(frozen=True)
class Fix:
    step: int
    camera: Pose
    pose: Pose
    inliers: int
    quality: float
    votes: int = 1


def compatible(a: Fix, b: Fix) -> bool:
    """Require another actual viewpoint, not a second encoding of the same frame."""
    view = a.camera.to(b.camera)
    if a.step == b.step or (view.length < 0.14 and abs(view.yaw) < 0.19):
        return False
    offset = a.pose.to(b.pose)
    return offset.length <= 0.31 and abs(offset.yaw) <= 0.14


def agree(options: list[Fix]) -> Fix | None:
    """Robust consensus before a large correction, even for many feature matches."""
    choices = []
    for pivot in options:
        voters = [pivot]
        # Count independent, mutually compatible matches. Do not make a bridge
        # from one room to another through a string of almost-equal locations.
        for proposal in sorted(options, key=lambda p: -p.quality):
            if all(compatible(p, proposal) for p in voters):
                voters.append(proposal)
        if len(voters) >= 2 and max(x.inliers for x in voters) >= 21:
            choices.append((sum(x.quality for x in voters), voters))
    if not choices:
        return None
    weight, chosen = max(choices, key=lambda pair: pair[0])
    best = max(chosen, key=lambda p: p.quality)
    for other, group in choices:
        delta = best.pose.to(group[0].pose)
        if other >= weight * 0.7 and (delta.length > 0.6 or abs(delta.yaw) > 0.30):
            return None
    result = Pose(
        sum(x.pose.x * x.quality for x in chosen) / weight,
        sum(x.pose.y * x.quality for x in chosen) / weight,
        math.atan2(
            sum(math.sin(x.pose.yaw) * x.quality for x in chosen),
            sum(math.cos(x.pose.yaw) * x.quality for x in chosen),
        ),
    )
    return Fix(best.step, best.camera, result, best.inliers, weight, len(chosen))


def proposal(view: View, match: Estimate, pose: Pose):
    if (
        match.inliers < 14
        or match.inliers < 0.28 * match.matches
        or match.spread < 41
        or match.error_px is None
        or match.error_px > 2.6
        or match.delta.length > 1.68
        or abs(match.delta.yaw) > 1.17
    ):
        return None
    estimate = view.pose.then(match.delta)
    drift = pose.to(estimate)
    if drift.length > 2.3 or abs(drift.yaw) > 0.85:
        return None
    quality = (
        min(78, match.inliers)
        * min(1.0, match.spread / 90)
        * math.sqrt(match.inliers / match.matches)
        / (1 + match.error_px + 0.6 * match.delta.length)
    )
    return Fix(view.step, view.pose, estimate, match.inliers, quality)


def localize(views: list[View], image: Ground, pose: Pose) -> Fix | None:
    """Retrieve a bounded set of neighboring cameras on the outgoing route."""
    candidates = []
    for view in views:
        offset = view.pose.to(pose)
        if offset.length < 3.0 and abs(offset.yaw) < 1.26:
            candidates.append((offset.length + 1.15 * abs(offset.yaw), view))
    if len(candidates) < 2:
        return None
    options = []
    for _, view in sorted(candidates, key=lambda pair: pair[0])[:8]:
        fix = proposal(view, relative_pose(view.image, image), pose)
        if fix is not None:
            options.append(fix)
    return agree(options)
