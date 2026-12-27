import math

import numpy as np

from nav.exploration import RADIUS, FloorMemory, shortest
from nav.geometry import Pose, motion_prior
from nav.trail import Corridor, Trail, View
from tests.test_geometry import view


def test_graph_corner_barrier():
    allowed = np.array([[1, 1, 0, 1], [1, 0, 1, 1], [0, 1, 1, 1]], bool)
    rows, cols, cost, _ = shortest(allowed, np.ones_like(allowed, float), (0, 0))
    d = {(i, j): v for i, j, v in zip(rows, cols, cost, strict=True)}
    assert math.isfinite(d[0, 1]) and math.isinf(d[1, 2])


def test_floor_estimate_needs_current_motion_support():
    t = Trail()
    mem = FloorMemory()
    for k in range(2):
        g = view()
        t.view = View(t.pose, g, k)
        t.free = Corridor(g)
        mem.observe(t)
        mem.observe(t)
    assert mem.clock == 2
    action, reason, plan = mem.propose(t, 0.25, target=(2.1, 0.0))
    assert reason == "approach_via_floor" and motion_prior(action).length <= 0.25001
    assert plan.distance > 0.25 and plan.waypoint[0] > 0
    t.free = Corridor(view(depth=0.27))
    assert not mem.propose(t, 0.25, target=(2.1, 0.0))
    assert FloorMemory().plan(t.pose) is None


def test_floor_update_bounds_clearance_age_and_reset():
    t = Trail()
    mem = FloorMemory()
    g = view()
    t.view = View(t.pose, g, 11)
    t.free = Corridor(g)
    mem.observe(t)
    assert mem.layers()[0][RADIUS, RADIUS]
    assert mem.propose(t, 0.55) is not None
    mem.clock += 50
    assert not mem.plan(t.pose)
    t.pose = Pose(120, 35)
    t.view = View(t.pose, g, 12)
    mem.observe(t)
    assert not mem.plan(t.pose)
