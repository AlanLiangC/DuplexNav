"""Visual route memory, local traversability and navigation toward saved views."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from nav.geometry import DepthClient, Ground, Pose, motion_prior, relative_pose
from nav.registration import refine
from nav.relocalization import localize
from nav.xvi_action import fit_prefix, turn, wrap


@dataclass
class View:
    pose: Pose
    image: Ground
    step: int


@dataclass
class Corridor:
    """A small top-down projection of visible support and obstacles.

    This is not collision ground truth. Never infer a clear floor from an
    empty image. Require contiguous evidence across a robot-sized strip.
    """

    ground: Ground
    obstacles: np.ndarray = field(init=False, repr=False)
    floor: np.ndarray = field(init=False, repr=False)

    def __post_init__(self):
        g = self.ground
        self.obstacles = g.cloud(g.solid & (g.forward < 3.5) & (np.abs(g.left) < 3.5))
        self.floor = g.cloud(g.floor & (g.forward < 3.5) & (np.abs(g.left) < 3.5))
        self.metrics = {}

    def scan(self, yaw: float = 0.0, width: float = 0.22):
        key = (round(yaw, 2), width)
        if key in self.metrics:
            return self.metrics[key]
        c, s = math.cos(yaw), math.sin(yaw)

        def project(cloud):
            x, y = cloud.T
            along = x * c + y * s
            return along, x * s - y * c

        x, y = project(self.obstacles)
        visible = x[(x > 0.13) & (np.abs(y) < width)]
        # Sparse points at a depth boundary are unreliable. Use the first
        # band with several independent samples, not the absolute minimum.
        near = None
        if len(visible) >= 8:
            ranges = np.bincount((visible / 0.06).astype(int))
            hits = np.flatnonzero(ranges >= 6)
            if len(hits):
                near = float(hits[0]) * 0.06
        x, y = project(self.floor)
        free = x[(np.abs(y) < width) & (x > 0.18) & (x < (near or 3.5) + 0.10)]
        far = None
        if len(free) >= 18:
            far = float(np.quantile(free, 0.87))
        result = (near, far)
        self.metrics[key] = result
        return result

    def capacity(self, yaw=0.0, width=0.22):
        near, far = self.scan(yaw, width)
        if near is not None and near < 0.43:
            return 0.0
        if far is None:
            return None
        return max(0.0, min(near - 0.30 if near else 3.0, far - 0.14))

    def direction(self, bearing: float, span=48, *, allow_unknown=False):
        """Nearest supported heading, favoring clearance over a few degrees."""
        candidates = []
        for deg in range(-span, span + 1, 8):
            angle = bearing + math.radians(deg)
            if abs(angle) > math.radians(54):
                continue
            space = self.capacity(angle)
            if space is None and allow_unknown:
                space = 0.29
            if space is not None and space >= 0.16:
                value = min(space, 0.9) - abs(deg) * 0.015 - abs(angle) * 0.03
                candidates.append((value, angle, space))
        if not candidates:
            return None
        return max(candidates)[1:]


def angular_distance(a, b):
    return abs(wrap(a - b))


def stride(distance, angle, limit):
    distance = min(float(distance), float(limit))
    if abs(angle) > math.radians(35):
        return turn(angle)
    return fit_prefix([(distance * math.cos(angle), distance * math.sin(angle), float(angle))], limit)


def point_on_ground(g: Ground, point):
    if not point:
        return None
    return g.sample(point[0] * 0.64, point[1] * 0.48)


class Trail:
    """Keyframes and a local odometry prior. Never carries across episodes."""

    def __init__(self, depth=None):
        self.depth = depth or DepthClient()
        self.pose = Pose()
        self.view: View | None = None
        self.origin: View | None = None
        self.positions: list[Pose] = []
        self.route: list[View] = []
        self.departures: list[View] = []
        self.outbound: list[View] = []
        self.landmarks: list[View] = []
        self.landmark_step = None
        self.last_action = None
        self.free: Corridor | None = None
        self.blocks = 0
        self.path_length = 0.0
        self.last_fix_distance: float | None = None
        self.anchor_match = False
        self.fixes = 0
        cv2.setNumThreads(1)

    def close(self):
        self.depth.close()

    def observe(self, frame, runtime):
        if self.view and self.view.image.id == frame.observation_id:
            return
        start = time.monotonic()
        requests, elapsed = getattr(self.depth, "requests", 0), getattr(self.depth, "elapsed_ms", 0)
        image = self.depth.estimate(frame)
        self.anchor_match = False
        self.landmark_step = None
        info = {}
        if self.view:
            prior = motion_prior(self.last_action)
            keyframes = [f for f in runtime.memory.keys if self.view.step < f.step_id < frame.step_id]
            measurement = refine(self.view.image, image, self.last_action, keyframes, self.depth)
            movement = measurement.delta
            self.pose = self.pose.then(movement)
            self.path_length += movement.length
            if prior.length > 0.19:
                if measurement.method != "prior" and movement.length < 0.32 * prior.length:
                    self.blocks += 1
                else:
                    self.blocks = 0
            info = dict(
                inliers=measurement.inliers,
                matches=measurement.matches,
                estimate=measurement.method,
                error_px=measurement.error_px,
                progress_ids=[f.observation_id for f in keyframes[-9:]],
                prior=prior.values(),
                delta=movement.values(),
            )
            # Match a saved viewpoint without any scene identifier or odometry
            # feedback. Limit drift correction to plausible local loop closures.
            if (
                self.origin
                and self.pose.length < 2.7
                and self.path_length > 1.0
                and abs(self.pose.yaw) < 0.82
            ):
                seen = relative_pose(self.origin.image, image)
                if (
                    seen.reliable
                    and seen.inliers >= 28
                    and seen.inliers >= 0.44 * seen.matches
                    and seen.spread > 72
                    and seen.delta.length < 1.5
                    and seen.delta.to(self.pose).length < 1.45
                    and angular_distance(seen.delta.yaw, self.pose.yaw) < 0.57
                ):
                    self.pose = seen.delta
                    self.anchor_match = True
                    self.fixes += 1
                    info.update(anchor_inliers=seen.inliers, anchor_step=self.origin.step)
            if self.outbound and not self.anchor_match:
                self._register_landmark(image, info)
            if self.anchor_match or self.landmark_step is not None:
                self.last_fix_distance = self.path_length
            if prior.length >= 0.1 and movement.length >= 0.09:
                # Keep the view facing down the path, before leaving a place.
                # An arrival followed by a turn can look entirely different.
                self.departures.append(self.view)
                if len(self.departures) > 160:
                    self.departures = self.departures[:64:2] + self.departures[64:]
        self.view = View(self.pose, image, frame.step_id)
        if self.origin is None:
            self.origin = self.view
        if not self.route or self.route[-1].pose.to(self.pose).length >= 0.28:
            self.route.append(self.view)
            if len(self.route) > 96:
                # Preserve older landmarks at a coarser spacing.
                self.route = self.route[:48:2] + self.route[48:]
        self.positions.append(self.pose)
        self.positions = self.positions[-160:]
        self.free = Corridor(image)
        near, far = self.free.scan()
        runtime.emit(
            "geometry.estimate",
            model=self.depth.metadata.get("model"),
            latency_ms=1000 * (time.monotonic() - start),
            depth_requests=getattr(self.depth, "requests", 1) - requests,
            depth_ms=getattr(self.depth, "elapsed_ms", image.latency_ms) - elapsed,
            tokens=self.depth.metadata.get("tokens"),
            calibrated=False,
            floor=image.has_floor,
            scale=image.scale,
            head_down_deg=round(math.degrees(image.angle), 2),
            local_pose=self.pose.values(),
            evidence_frame_ids=[frame.observation_id],
            anchor_match=self.anchor_match,
            front_surface_m=near,
            support_m=far,
            **info,
        )

    def _register_landmark(self, image, info):
        """Only align against views saved before the return segment."""
        fix = localize(self.landmarks, image, self.pose)
        if fix:
            info.update(
                landmark_step=fix.step,
                landmark_inliers=fix.inliers,
                landmark_views=fix.votes,
                correction=self.pose.to(fix.pose).values(),
            )
            self.pose = fix.pose
            self.fixes += 1
            self.landmark_step = fix.step
            return
        candidates = []
        for view in self.outbound[1:]:
            expected = view.pose.to(self.pose)
            if expected.length < 1.8 and abs(expected.yaw) < 0.86:
                candidates.append((expected.length + abs(expected.yaw) * 0.8, view, expected))
        for _, view, expected in sorted(candidates, key=lambda t: t[0])[:2]:
            match = relative_pose(view.image, image)
            if (
                match.reliable
                and match.inliers >= 32
                and match.inliers >= 0.5 * match.matches
                and match.spread > 72
                and match.delta.length < 1.2
                and expected.to(match.delta).length < 1.15
                and angular_distance(expected.yaw, match.delta.yaw) < 0.54
            ):
                self.pose = view.pose.then(match.delta)
                self.fixes += 1
                self.landmark_step = view.step
                info.update(landmark_step=view.step, landmark_inliers=match.inliers)
                break

    def novelty(self, angle, reach=1.2):
        """Approximate meters to the closest previously occupied place."""
        point = self.pose.then(Pose(reach * math.cos(angle), reach * math.sin(angle)))
        return min((math.hypot(p.x - point.x, p.y - point.y) for p in self.positions), default=reach)

    def local(self, point):
        return self.pose.to(Pose(*point))

    def target(self, point):
        coords = point_on_ground(self.view.image, point)
        if coords is not None:
            return tuple(map(float, self.pose.transform(coords[:2])))
        return None

    def loop(self):
        if len(self.positions) < 6:
            return False
        return (
            sum(
                p.to(self.pose).length < 0.42 and angular_distance(p.yaw, self.pose.yaw) < 0.45
                for p in self.positions[-13:-1]
            )
            >= 2
        )


class SideApproach:
    """Try a short supported route around a near obstruction.

    When the object is visible beyond furniture, turning back toward its
    bearing after every step will keep steering into the same obstacle.
    Track lateral progress in the original line-of-sight frame. Each stride
    requires a fresh floor observation, even after a successful first step.
    """

    def __init__(self, trail: Trail, target):
        goal = trail.local(target)
        self.origin = Pose(trail.pose.x, trail.pose.y, wrap(trail.pose.yaw + goal.bearing))
        self.target = target
        self.remaining = 7
        self.flipped = False

        def preference(sign):
            heading = goal.bearing + sign * 0.76
            near, far = trail.free.scan(heading, 0.19)
            return (
                min(near or 1, far or 0.3, 1.4) + 0.38 * trail.novelty(heading, 0.9) + (0.45 if far else 0)
            )

        self.side = max((1, -1), key=preference)

    def next(self, trail: Trail, limit: float):
        self.remaining -= 1
        goal = trail.local(self.target)
        offset = self.origin.to(trail.pose)
        lateral = offset.y * self.side
        if self.remaining < 0 or lateral > 1.33 or goal.length < 0.74:
            return None
        if lateral < 0.74:
            heading = wrap(self.origin.yaw + self.side * 1.38 - trail.pose.yaw)
        else:
            # Walk along the side, keeping the object on the inside.
            heading = wrap(self.origin.yaw - trail.pose.yaw)
            if offset.x > 0.48:
                return None
        if abs(heading) > 0.68:
            return turn(heading), "inspect_side"
        choice = trail.free.direction(heading, span=32)
        if not choice or trail.blocks >= 2:
            if self.flipped or lateral >= 0.28:
                return None
            self.flipped = True
            self.side *= -1
            return turn(self.side * math.pi / 2), "inspect_other_side"
        angle, cap = choice
        return stride(min(0.50, cap), angle, limit), "skirt_obstacle"


class ReturnPlan:
    """Return along visual waypoints in reverse order. No previous command is replayed."""

    def __init__(self, trail: Trail):
        self.steps = 0
        self.frontier = [v.pose for v in trail.route]
        trail.outbound = trail.route.copy()
        self.initial = len(self.frontier)
        self.search_turns = 0
        self.retries = 0
        self.side = 1
        self.arrival_checks = 0
        self.reoriented = False
        self.detour = False
        self.avoid = None

    def goal(self, pose: Pose):
        # Walking closer to an earlier landmark can skip redundant samples.
        for i, node in enumerate(self.frontier[:-2]):
            if pose.to(node).length < 0.47:
                del self.frontier[i + 1 :]
                break
        while len(self.frontier) > 1:
            node = self.frontier[-1]
            if pose.to(node).length < 0.35:
                self.frontier.pop()
            elif pose.to(self.frontier[-2]).length < 0.52:
                self.frontier.pop()
            else:
                break
        return pose.to(self.frontier[-1])

    def next(self, trail: Trail, limit):
        self.steps += 1
        pose = trail.pose
        goal = self.goal(pose)
        final = len(self.frontier) == 1 or (pose.length < 0.38 and len(self.frontier) < 4)
        if final and pose.length < 0.46 and (not self.detour or trail.anchor_match):
            # Check the original viewing direction rather than identifying
            # an unrelated piece of similar furniture as the departure point.
            if abs(pose.yaw) > 0.28:
                self.reoriented = True
                return turn(-pose.yaw), "home_view"
            if trail.anchor_match:
                return "STOP", "home_rgb_match"
            self.arrival_checks += 1
            return None, "home_check"
        if self.steps > max(12, self.initial * 3 + 5):
            return None, "home_uncertain"
        if self.detour:
            if self.avoid and self.avoid.to(pose).length >= 0.36:
                self.detour = False
            else:
                return self._recover(trail, goal, limit)
        # Cross a clear, previously traversed corridor toward a more distant
        # waypoint when the outbound path had doubled back into this corridor.
        for ix, earlier in enumerate(self.frontier[:-1]):
            delta = pose.to(earlier)
            if delta.length > 1.7 or abs(delta.bearing) > 0.56:
                continue
            space = trail.free.capacity(delta.bearing)
            if space is not None and space + 0.06 >= delta.length:
                del self.frontier[ix + 1 :]
                goal = delta
                break
        if abs(goal.bearing) > math.radians(35):
            return turn(goal.bearing), "home_align"
        # A verified path in the opposite direction is only a prior. Check
        # the live RGB for new obstructions before taking another step.
        corridor = trail.free
        direct = corridor.capacity(goal.bearing, width=0.18)
        heading = goal.bearing
        if (direct is not None and direct < 0.19) or trail.blocks >= 2:
            option = corridor.direction(goal.bearing, span=32)
            if option is None:
                self.retries += 1
                self.detour, self.avoid = True, pose
                self.search_turns = 0
                return self._recover(trail, goal, limit)
            heading, direct = option
        d = min(max(0.18, goal.length), direct if direct is not None else 0.31, limit)
        return stride(d, heading, limit), "home_waypoint"

    def _recover(self, trail, goal, limit):
        """Keep the current heading long enough to inspect a side corridor."""
        if self.search_turns >= 4:
            return None, "home_detour"
        choices = []
        for degree in range(-30, 31, 10):
            angle = math.radians(degree)
            cap = trail.free.capacity(angle, 0.19)
            if cap is None or cap < 0.24:
                continue
            depth = min(cap, 0.48)
            end = trail.pose.then(Pose(depth * math.cos(angle), depth * math.sin(angle)))
            onward = min(end.to(p).length for p in self.frontier[-4:])
            score = depth + 0.38 * math.cos(angle - goal.bearing) - 0.7 * onward
            choices.append((score, angle, depth))
        if choices:
            _, heading, d = max(choices)
            self.search_turns += 1
            return stride(d, heading, limit), "home_side_step"
        if self.search_turns == 0:
            self.side = 1 if (trail.free.capacity(0.72) or 0) >= (trail.free.capacity(-0.72) or 0) else -1
            if self.retries % 2 == 0:
                self.side *= -1
        self.search_turns += 1
        return turn(math.radians(self.side * 70)), "home_reobserve"
