"""A bounded, episode-local memory of floors estimated from live monocular RGB.

Raster coordinates are relative to the first camera. There is no input for a
scene, absolute pose or ground-truth map. The graph only nominates an area to
inspect. Before a walk, the current depth estimate must still support it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from nav.geometry import Pose
from nav.trail import Trail, stride
from nav.xvi_action import turn

CELL = 0.12
RADIUS = 150
WIDTH = RADIUS * 2 + 1
NEIGHBORS = ((-1, 0), (0, -1), (1, 0), (0, 1), (-1, 1), (1, 1), (1, -1), (-1, -1))
KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


@dataclass(frozen=True)
class Proposal:
    waypoint: tuple[float, float]
    destination: tuple[float, float]
    distance: float
    supported: int
    exploratory: bool


def shortest(mask, penalty, origin):
    """Connected supported cells with nonnegative traversal costs, no cut corners."""
    row, col = np.nonzero(mask)
    index = np.full(mask.shape, -1, np.int32)
    index[row, col] = np.arange(len(row))
    y, x = origin
    start = int(index[y, x])
    if start < 0 or len(row) < 3:
        return None
    # The caller masks the outer edge. Filter the edges here as well so this
    # primitive can be used independently on small synthetic floor plans.
    src, dst, cost = [], [], []
    for dy, dx in NEIGHBORS:
        yy, xx = row + dy, col + dx
        ok = np.nonzero((yy >= 0) & (xx >= 0) & (yy < mask.shape[0]) & (xx < mask.shape[1]))[0]
        if dx and dy:
            ok = ok[mask[row[ok], xx[ok]] & mask[yy[ok], col[ok]]]
        ok = ok[mask[yy[ok], xx[ok]]]
        src.append(ok)
        dst.append(index[yy[ok], xx[ok]])
        cost.append(math.hypot(dx, dy) * CELL * penalty[yy[ok], xx[ok]])
    graph = csr_matrix(
        (np.concatenate(cost), (np.concatenate(src), np.concatenate(dst))), shape=(len(row), len(row))
    )
    distance, parent = dijkstra(graph, indices=start, return_predecessors=True, limit=9.0)
    return row, col, distance, parent


class FloorMemory:
    def __init__(self):
        self.clock = 0
        self.floor = np.zeros((WIDTH, WIDTH), np.uint16)
        self.blocked = np.zeros_like(self.floor)
        self.visited = np.zeros_like(self.floor)
        self.prev = None
        self.last_step = None
        self.focus = None
        self.age = 0
        self.turns = 0

    @staticmethod
    def cell(point):
        x, y = point
        return round(x / CELL) + RADIUS, round(y / CELL) + RADIUS

    @staticmethod
    def _record(plane, points, epoch, count):
        coords = np.rint(points / CELL).astype(np.int32) + RADIUS
        x, y = coords.T
        valid = (x >= 0) & (y >= 0) & (x < WIDTH) & (y < WIDTH)
        bins = np.bincount(y[valid] * WIDTH + x[valid], minlength=WIDTH * WIDTH)
        plane[bins.reshape(plane.shape) >= count] = epoch

    def observe(self, trail: Trail):
        if trail.view.step == self.last_step:
            return
        self.last_step = trail.view.step
        self.clock += 1
        self.age += 1
        pose = trail.pose
        pos = self.cell((pose.x, pose.y))
        if min(pos) < 2 or max(pos) >= WIDTH - 2:
            self.prev = None
            return
        self._record(self.floor, pose.transform(trail.free.floor), self.clock, 3)
        self._record(self.blocked, pose.transform(trail.free.obstacles), self.clock, 6)
        if self.prev and math.dist(self.prev, pos) * CELL < 0.9:
            cv2.line(self.visited, self.prev, pos, self.clock, 3)
        cv2.circle(self.visited, pos, 2, self.clock, -1)
        self.prev = pos

    def layers(self):
        # Contrary evidence clears stale obstacles. Retire old observations to
        # avoid turning accumulated yaw drift into permanent obstructions.
        since = max(1, self.clock - 44)
        occupied = (self.blocked >= since) & (self.blocked >= self.floor) & (self.blocked > self.visited)
        blocked = cv2.dilate(occupied.astype("uint8"), KERNEL, iterations=2)
        free = ((self.floor >= since) & (self.floor > self.blocked)).astype("uint8")
        support = cv2.morphologyEx(free, cv2.MORPH_CLOSE, KERNEL, iterations=1)
        safe = (support > 0) & (blocked == 0)
        trail = (self.visited >= since) & (self.visited >= self.blocked)
        safe |= trail
        if self.prev is not None:
            # The lens may crop the bottom half metre of a corridor. Connect
            # the current footprint to nearby floor only for planning. Fresh
            # image-space support is checked before moving.
            bridge = np.zeros_like(support)
            cv2.circle(bridge, self.prev, 5, 1, -1)
            safe |= (bridge > 0) & (blocked == 0)
        safe[[0, -1], :] = False
        safe[:, [0, -1]] = False
        return safe, support, blocked

    def plan(self, pose, passages=(), target=None):
        if self.prev is None:
            return None
        safe, support, blocked = self.layers()
        clearance = cv2.distanceTransform((blocked == 0).astype("uint8"), cv2.DIST_L2, 3)
        penalty = 1 + 0.62 * np.clip((3.0 - clearance) / 3.0, 0, 1)
        start = self.prev[::-1]
        graph = shortest(safe, penalty, start)
        if graph is None:
            return None
        row, col, cost, parent = graph
        good = (support[row, col] > 0) & np.isfinite(cost) & (cost > 0.37)
        if not good.any():
            return None
        xy = np.column_stack((col - RADIUS, row - RADIUS)) * CELL
        if target is not None:
            # The corner behind a sofa might be inaccessible. Stop predicting
            # a bypass unless the graph actually reaches a closer place.
            residual = np.linalg.norm(xy - np.array(target), axis=1)
            initial = pose.to(Pose(*target)).length
            good &= (residual < initial - 0.26) & (cost < 4.0)
            value = -residual - 0.14 * cost
        else:
            separation = cv2.distanceTransform((self.visited == 0).astype("uint8"), cv2.DIST_L2, 5)
            novelty = separation[row, col] * CELL
            good &= (novelty > 0.49) & (cost >= 0.86)
            if not good.any():
                return None
            known = (support != 0) | (blocked != 0) | (self.visited != 0)
            unexplored = cv2.blur((~known).astype("f"), (17, 17))[row, col]
            to = pose.inverse().transform(xy)
            heading = np.arctan2(to[:, 1], to[:, 0])
            value = (
                np.minimum(1.75, novelty)
                + 1.05 * unexplored
                - 0.21 * cost
                + 0.15 * np.minimum(4, clearance[row, col])
                + 0.19 * np.cos(heading)
            )
            for point in passages[-6:]:
                d = np.linalg.norm(xy - point, axis=1)
                value += 0.3 * np.clip(1.0 - d / 1.45, 0, 1)
            if self.focus is not None and self.age < 6:
                value += 0.85 * np.clip(1 - np.linalg.norm(xy - self.focus, axis=1) / 1.0, 0, 1)
        if not good.any():
            return None
        value[~good] = -np.inf
        dest = int(np.argmax(value))
        steps = [dest]
        while parent[steps[-1]] >= 0:
            steps.append(int(parent[steps[-1]]))
        steps.reverse()
        # A short lookahead reduces the effect of the eight grid headings.
        waypoint = steps[min(5, len(steps) - 1)]
        return Proposal(
            tuple(map(float, xy[waypoint])),
            tuple(map(float, xy[dest])),
            round(float(cost[dest]), 3),
            int(good.sum()),
            target is None,
        )

    def propose(self, trail, limit, passages=(), target=None):
        plan = self.plan(trail.pose, passages, target)
        if not plan or self.turns >= 3:
            self.turns = 0
            self.focus = None
            return None
        relative = trail.local(plan.waypoint)
        if abs(relative.bearing) > 0.6:
            self.turns += 1
            action = turn(relative.bearing)
            cause = "face_frontier" if plan.exploratory else "face_bypass"
        else:
            choice = trail.free.direction(relative.bearing, span=16)
            if not choice or trail.blocks >= 2:
                self.focus = None
                return None
            angle, available = choice
            if abs(angle) > 0.60:
                self.turns += 1
            else:
                self.turns = 0
            action = stride(min(available, relative.length, 0.52), angle, limit)
            cause = "explore_frontier" if plan.exploratory else "approach_via_floor"
        if not self.focus or math.dist(self.focus, plan.destination) > 0.6:
            self.age = 0
        self.focus = plan.destination
        return action, cause, plan
