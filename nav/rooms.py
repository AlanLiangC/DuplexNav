"""Local doorway approach from a visual hint and estimated floor support.

A point at a side door is usually hidden behind a corner until the robot reaches
the threshold. Separate approaching the opening from turning to inspect it. The
predicted floor only ranks local proposals. No cell from a simulator map is read.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from brain.passages import Opening
from nav.camera import CX, CY, F, perspective
from nav.geometry import LENS_AHEAD, NOMINAL_HEIGHT, Pose
from nav.trail import point_on_ground, stride
from nav.xvi_action import head_pitch, turn, wrap


@dataclass
class Door:
    gate: tuple[float, float]
    yaw: float
    side: bool
    room: str
    fit: str
    source: str
    step: int
    attempts: int = 0
    glimpse: bool = False

    def position(self, advance):
        return (self.gate[0] + advance * math.cos(self.yaw), self.gate[1] + advance * math.sin(self.yaw))

    def passed(self, p):
        delta = Pose(*self.gate, self.yaw).to(p)
        return 0.19 <= delta.x <= 1.25 and abs(delta.y) < 0.68


def on_floor(trail, pixel):
    """Reject points on furniture unless the projected floor is also visible nearby."""
    g = trail.view.image
    if not g.has_floor or not len(trail.free.floor):
        return None
    location = point_on_ground(g, pixel)
    if location and abs(location[2]) < 0.22:
        return location[:2]
    u, v = perspective(pixel[0] * 0.64, pixel[1] * 0.48)
    a, b = (u - CX) / F, (v - CY) / F
    down = g.sin + b * g.cos
    if down < 0.24:
        return None
    depth = NOMINAL_HEIGHT / down
    xy = np.array([LENS_AHEAD + depth * (g.cos - b * g.sin), -depth * a])
    distance = np.linalg.norm(trail.free.floor - xy, axis=1)
    local = trail.free.floor[distance < 0.49]
    if len(local) < 22:
        return None
    return tuple(map(float, np.median(local, axis=0)))


def doorway(trail, opening: Opening, step: int):
    if opening.confidence < 0.72:
        return None
    xy = on_floor(trail, opening.threshold)
    if not xy or not (0.55 <= math.hypot(*xy) <= 4.8) or xy[0] < 0.3:
        return None
    x, y = xy
    angle = math.atan2(y, x)
    side = {"ahead": 0, "right": -1, "left": 1}[opening.side]
    if side * angle < -0.13:
        side = 0
    heading = angle if not side else side * min(1.64, 1.24 + abs(angle) * 0.45)
    return Door(
        tuple(map(float, trail.pose.transform(xy))),
        wrap(trail.pose.yaw + heading),
        bool(side),
        opening.room,
        opening.fit,
        trail.view.image.id,
        step,
    )


def aisle(trail, dest):
    """Find a supported first leg, including sideways access around near furniture."""
    if abs(dest.bearing) > 1.47:
        return None
    choices = []
    for deg in range(-56, 57, 4):
        yaw = math.radians(deg)
        error = abs(wrap(yaw - dest.bearing))
        if error > 1.56:
            continue
        capacity = trail.free.capacity(yaw)
        if capacity is None or capacity < 0.21:
            continue
        reach = min(0.83, capacity, dest.length)
        end = Pose(reach * math.cos(yaw), reach * math.sin(yaw))
        gain = dest.length - end.to(dest).length
        # Near a bed corner the first step may be almost perpendicular to
        # the door. Reobserve after rotating before any translation.
        value = 1.76 * gain + 0.50 * reach + 0.16 * min(trail.novelty(yaw, reach), 0.9) - 0.19 * abs(yaw)
        choices.append((value, yaw, capacity))
    if choices:
        _, angle, space = max(choices)
        return angle, space
    return None


def face_floor(trail, dest):
    """A turn only. Scattered pixels never authorize stepping into blind space."""
    floor = trail.free.floor
    near = floor[(np.linalg.norm(floor, axis=1) < 1.48) & (floor[:, 0] > 0.25)]
    if len(near) < 68:
        return None
    x, y = np.median(near, axis=0)
    angle = math.atan2(y, x)
    if abs(angle) > 0.44 and abs(wrap(angle - dest.bearing)) < 1.7:
        return turn(angle)
    return None


def short_aisle(trail, dest):
    """Near a corner, require a continuous strip from a second, lower view."""
    if trail.blocks or not trail.view.image.has_floor:
        return None
    scores = []
    for angle in range(-32, 33, 2):
        yaw = math.radians(angle)
        if abs(wrap(yaw - dest.bearing)) > 1.50:
            continue
        width = 0.20
        capacity = trail.free.capacity(yaw, width)
        if not capacity or capacity < 0.34:
            continue
        surface, far = trail.free.scan(yaw, width)
        if not far or far < 0.62 or (surface is not None and surface < 0.64):
            continue
        scores.append((min(0.65, capacity) + 0.20 * math.cos(yaw - dest.bearing) - 0.15 * abs(yaw), yaw))
    if not scores:
        return None
    return max(scores)[1]


class RoomGuide:
    def __init__(self):
        self.openings: list[Door] = []
        self.done: list[tuple[float, float]] = []
        self.current: Door | None = None
        self.scanned: list[Pose] = []
        self.started = 0
        self.looked = False
        self.last = -100
        self.last_request = None
        self.no_walk = 0
        self.down = False
        self.restore = False
        self.low_checks = 0

    def committed(self, cause):
        self.down = cause == "inspect_aisle"
        self.restore = cause == "short_aisle"
        self.low_checks += int(self.down)

    def recheck(self, trail, limit):
        if self.down and self.current and trail.view.image.head_deg < -9:
            dest = trail.local(self.current.gate)
            yaw = short_aisle(trail, dest)
            if yaw is not None:
                self.no_walk = 0
                return stride(0.27, yaw, limit), "short_aisle"
        if (self.down or self.restore) and abs(trail.view.image.head_deg) > 8:
            return head_pitch(0), "opening_floor"
        return None

    def needs_survey(self, trail, step, *, recovery=False):
        if len(self.scanned) >= 25 or self.last_request == trail.view.image.id:
            return False
        if abs(trail.view.image.head_deg) > 19 or not trail.view.image.has_floor:
            return False
        if self.current and self.current.glimpse and self.current.attempts == 1:
            return True
        if self.current and not recovery and self.current.side and step - self.last < 3:
            return False
        if not recovery and step - self.last < 2:
            return False
        return not any(
            p.to(trail.pose).length < 0.72 and abs(wrap(p.yaw - trail.pose.yaw)) < 0.66
            for p in self.scanned
        )

    def observe(self, trail, step, candidates):
        self.last = step
        self.last_request = trail.view.image.id
        self.scanned.append(trail.pose)
        added = []
        for view in candidates:
            door = doorway(trail, view, step)
            if not door or any(math.dist(door.gate, p) < 0.94 for p in self.done):
                continue
            if any(door.passed(p) for p in trail.positions):
                continue
            known = next((d for d in self.openings if math.dist(d.gate, door.gate) < 0.83), None)
            if known:
                # The same opening becomes an "ahead" view once we turn.
                # Keep its original inward direction while approaching it.
                if known is self.current or known.source == door.source or (known.side and not door.side):
                    continue
                self.openings.remove(known)
            self.openings.append(door)
            added.append(door)
        return added

    def finish(self):
        if self.current is not None:
            self.done.append(self.current.gate)
            self.openings = [d for d in self.openings if math.dist(d.gate, self.current.gate) > 0.90]
        self.current = None
        self.no_walk = 0
        self.looked = False

    def offer(self, trail, step, recovery):
        self.openings = [
            d for d in self.openings if step - d.step < 20 and not any(d.passed(p) for p in trail.positions)
        ]
        choices = []
        for d in self.openings:
            goal = trail.local(d.gate)
            if goal.length > 4.6 or (abs(goal.bearing) > 1.95 and not recovery):
                continue
            if goal.length < 0.37 and not d.side:
                continue
            if step - d.step > 9 and not recovery:
                continue
            novelty = trail.novelty(goal.bearing, goal.length)
            fit = {"likely": 1.35, "possible": 0.55, "unlikely": -1.25}[d.fit]
            # Check a partially occluded room before committing to a long
            # straight path into an unrelated area. The threshold can be far
            # inside the room for the first, very oblique, observation.
            partial = d.side and abs(wrap(d.yaw - trail.pose.yaw)) > 0.84
            side_bonus = (1.24 if partial else 0.71) if d.side else 0.0
            if d.room == "corridor":
                fit += 0.22
            if d.room in ("kitchen", "bathroom", "balcony") and d.fit == "unlikely" and not partial:
                fit -= 0.74
            value = (
                fit
                + side_bonus
                + 0.60 * min(1.9, novelty)
                - 0.13 * goal.length
                - 0.18 * abs(goal.bearing)
                - 0.032 * (step - d.step)
            )
            if value > (0.13 if recovery else 0.68):
                choices.append((value, d))
        if not choices:
            return
        self.current = max(choices, key=lambda x: x[0])[1]
        self.started = step
        self.low_checks = 0
        self.no_walk = 0
        self.looked = False

    def follow(self, trail, step, limit, *, recovery=False):
        if self.current and not self.current.side and self.current.fit != "likely":
            if trail.local(self.current.gate).length < 0.95 and any(
                d.side and step - d.step <= 5 and abs(trail.local(d.gate).bearing) < 1.85
                for d in self.openings
            ):
                self.finish()
        if self.current is None:
            self.offer(trail, step, recovery)
        d = self.current
        if not d:
            return None
        d.attempts += 1
        if (
            d.passed(trail.pose)
            or step - self.started >= 14
            or trail.blocks >= 2
            or self.no_walk >= 3
            or d.attempts > 16
        ):
            self.finish()
            return None
        gate = trail.local(d.gate)
        if (
            d.attempts == 1
            and d.side
            and abs(gate.bearing) > 0.58
            and abs(gate.y) > 1.22
            and abs(wrap(d.yaw - trail.pose.yaw)) > 0.87
        ):
            d.glimpse = True
            self.no_walk += 1
            return turn(gate.bearing), "face_side_room"
        near = trail.local(d.position(-0.58 if d.side else -0.12))
        if near.length < 0.37 or gate.length < 0.62 or gate.length < 0.93 and abs(near.bearing) > 1.10:
            self.looked = True
        dest = trail.local(d.position(0.52)) if self.looked else near
        if dest.length < 0.24:
            self.finish()
            return None
        if abs(dest.bearing) > (0.62 if self.looked else 1.47):
            self.no_walk += 1
            return turn(dest.bearing), "face_opening"
        choice = trail.free.direction(dest.bearing, span=24) if self.looked else aisle(trail, dest)
        if choice:
            yaw, space = choice
            if abs(yaw) > 0.60:
                self.no_walk += 1
                return turn(yaw), "face_opening"
            self.no_walk = 0
            return stride(
                min(0.51, dest.length, space), yaw, limit
            ), "enter_opening" if self.looked else "approach_opening"
        self.no_walk += 1
        if (
            self.low_checks < 2
            and abs(trail.view.image.head_deg) < 9
            and short_aisle(trail, dest) is not None
        ):
            return head_pitch(-18), "inspect_aisle"
        if not self.looked:
            if proposal := face_floor(trail, dest):
                return proposal, "face_aisle"
        if trail.view.image.head_deg > 9:
            return head_pitch(0), "opening_floor"
        if abs(dest.bearing) > 0.20:
            return turn(dest.bearing), "face_opening"
        self.finish()
        return None
