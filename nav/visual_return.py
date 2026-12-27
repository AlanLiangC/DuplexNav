"""Localize against earlier outbound camera views in a static simulator.

A rendered RGB pair can constrain small motions much better than integrating
two long opposite paths. Each reverse step requires live visual registration
on a short segment previously traversed by the simulated body. There is no
command log or access to the simulator's pose in this controller. It is not
a physical robot controller: a front camera cannot monitor a changing rear
clearance. The separate hardware adapter must not send these proposals.
"""

from __future__ import annotations

import math
from collections import Counter

from nav.geometry import Pose, relative_pose
from nav.registration import register_pair
from nav.trail import ReturnPlan, Trail, View, angular_distance
from nav.xvi_action import fit_prefix, turn, wrap


def registered_offset(view: View, current: View):
    """From a trusted short baseline, return the current camera in the saved base."""
    expected = view.pose.to(current.pose)
    if expected.length > 1.4 or abs(expected.yaw) > 1.12:
        return None
    match = relative_pose(view.image, current.image)
    if expected.length < 0.90 and abs(expected.yaw) < 0.75 and not match.reliable:
        pair = register_pair(view.image, current.image)
        if pair and pair.method in {"bidirectional", "paired_flow"}:
            match = pair
    if (
        not match.reliable
        or match.inliers < 21
        or match.inliers < 0.40 * match.matches
        or match.spread < 59
        or match.delta.length > 1.1
        or expected.to(match.delta).length > 0.74
        or angular_distance(match.delta.yaw, expected.yaw) > 0.58
    ):
        return None
    return match


def back_to_view(offset: Pose, limit):
    """Compute a fresh, short correction in the *current* body frame."""
    goal = offset.inverse()
    angle = wrap(goal.bearing + math.pi)
    if (
        offset.x <= 0.09
        or abs(offset.y) > 0.33
        or abs(angle) > 0.57
        or abs(offset.bearing) > 0.71
        or goal.length > 0.94
    ):
        return None
    distance = min(limit, 0.46, max(0.13, goal.length - 0.035))
    return fit_prefix([(-distance * math.cos(angle), -distance * math.sin(angle), angle)], limit)


class VisualReturn(ReturnPlan):
    """Prefer re-localization in a known viewing direction over open-loop turns."""

    def __init__(self, trail: Trail):
        super().__init__(trail)
        nodes = [trail.origin]
        for view in trail.departures:
            # Head-only observations do not form another waypoint.
            offset = nodes[-1].pose.to(view.pose)
            # At the very first step a wall may have forced a large turn.
            # Preserve the direction of departure for registration. The home
            # camera remains a separate, mandatory final check.
            if offset.length >= 0.12 or abs(offset.yaw) > 0.85:
                nodes.append(view)
        self.references = {id(v.pose): v for v in nodes}
        # Archived views behind us may still resolve localization even when
        # they are no longer on the route that remains to be traversed.
        archived = {v.step: v for v in (*trail.route, *nodes)}
        trail.landmarks = list(archived.values())
        self.frontier = [v.pose for v in nodes]
        self.initial = len(nodes)
        self.attempts = Counter()
        self.forward = set()
        self.forward_since = None
        self.registration = {}
        self.trail = trail
        self._sync()

    def _sync(self):
        # No alignment to discarded loops further down the outgoing route.
        self.trail.outbound = [self.references[id(p)] for p in self.frontier]

    def next(self, trail, limit):
        self.registration = {}
        if trail.anchor_match and trail.pose.length < 0.38:
            return "STOP", "home_rgb_match"
        while self.frontier:
            ref = self.references[id(self.frontier[-1])]
            final = len(self.frontier) == 1
            delta = trail.pose.to(ref.pose)
            match = registered_offset(ref, trail.view)
            if match is not None:
                delta = match.delta.inverse()
                self.registration = dict(
                    reference_step=ref.step, inliers=match.inliers, relative=delta.values()
                )
                if final and delta.length < 0.32 and abs(delta.yaw) < 0.45:
                    return "STOP", "home_rgb_match"
            # Only the actual home check can complete the last segment.
            if not final and delta.length < 0.26:
                self.frontier.pop()
                self._sync()
                self.detour = False
                self.search_turns = 0
                continue
            self.attempts[ref.step] += 1
            if (
                ref.step in self.forward
                or self.attempts[ref.step] > 5
                or trail.blocks >= 2
                or delta.length > 1.08
                or self.detour
            ):
                break
            # If we can see the original view, track that view while stepping
            # back. If it disappeared, never reverse based on odometry alone.
            if match is not None:
                action = back_to_view(match.delta, limit)
                if action:
                    return action, "home_visual_step"
                # The body may have drifted sideways even though the previous
                # camera remained in view. Recheck the match after aligning.
                heading = wrap(delta.bearing + math.pi)
                if (
                    abs(match.delta.bearing) < 0.70
                    and abs(match.delta.y) < 0.32
                    and 0.57 < abs(heading) < 1.05
                    and self.attempts[ref.step] < 3
                ):
                    return turn(heading), "home_correct_heading"
            if self.forward_since is not None and not final:
                # Facing the opposite way is expected while traversing the
                # outgoing corridor in the forward gait. A clock-based retry
                # can produce another full rotation at exactly the same spot.
                # Only turn back for a new fix after real distance travelled.
                since = max(self.forward_since, trail.last_fix_distance or 0)
                if trail.path_length - since < 1.65 or delta.length > 0.82:
                    break
                self.forward_since = None
            if abs(delta.yaw) > 0.36 and self.attempts[ref.step] <= 3:
                return turn(delta.yaw), "home_face_landmark"
            break
        self.forward.add(ref.step)
        if self.forward_since is None:
            self.forward_since = trail.path_length
        action = super().next(trail, limit)
        self._sync()
        return action
