import math
from types import SimpleNamespace

import numpy as np
import pytest

from brain.grounding import locate
from contracts.messages import RunSpec
from gateway.services import required
from nav import geometry
from nav.camera import (
    CX,
    CY,
    HEIGHT,
    RAY_Y,
    SHAPE,
    STRIDE,
    WIDTH,
    F,
    K,
    decode,
    encode,
    perspective,
    raw_pixels,
)
from nav.geometry import Ground, Pose, camera_axes, integrate, motion_prior, relative_pose
from nav.lightnav import Frame
from nav.trail import Corridor, ReturnPlan, Trail, stride


def view(depth=None, pitch=0.0, floor=True, identity="view"):
    tilt = math.radians(25 - pitch)
    n = np.zeros((*SHAPE, 3), np.float32)
    if floor:
        z = 1.25 / np.maximum(0.01, math.sin(tilt) + RAY_Y * math.cos(tilt))
        n[..., 1] = -math.cos(tilt)
        n[..., 2] = -math.sin(tilt)
    else:
        z = np.full(SHAPE, 1.4, np.float32)
        n[..., 2] = -1
    if depth is not None:
        wall = depth < z
        n[wall] = [0, 0, -1]
        z[wall] = depth
    return Ground(identity, np.zeros((HEIGHT, WIDTH), dtype="uint8"), z, n, pitch, 23.0)


def test_geometry_is_a_separate_explicit_experiment():
    for profile in ("lightnav", "lightnav_progress", "duplex", "duplex_spatial"):
        spec = RunSpec(mode="home10_eval", policy_profile=profile, episode_ids=[17])
        assert ("depth" in required(spec)) == (profile == "duplex_spatial")
        assert ("vision" in required(spec)) == profile.startswith("duplex")


def test_optical_axes_and_invalid_pixels():
    c = np.array([CX, 34, 212, 405])
    v = np.array([CY, 56, 178, 203])
    x, y = raw_pixels(c, v)
    assert np.allclose(perspective(x, y), [c, v])
    assert np.allclose((x[0], y[0]), (319.5, 239.5))
    source = np.random.default_rng(42).uniform(0.2, 7, (HEIGHT, WIDTH))
    source[0, 0] = np.inf
    normals = np.zeros((HEIGHT, WIDTH, 3), np.float32)
    normals[..., 1] = -1
    packet = encode(source, normals)
    z, n = decode(packet)
    assert z[0, 0] == 0
    assert np.allclose(z[1:, 1:], source[STRIDE::STRIDE, STRIDE::STRIDE], atol=0.00051)
    assert np.allclose(n[..., 1], -1)
    with pytest.raises(ValueError):
        decode(packet[:-1])
    with pytest.raises(ValueError):
        encode(source[:20], normals)
    with pytest.raises(ValueError):
        decode("not depth data")


def test_no_floor_cannot_be_interpreted_as_walkable():
    g = view(floor=False)
    assert not g.has_floor and not g.floor.any()
    assert Corridor(g).capacity() is None
    assert g.sample(-10, 90) is None
    assert g.sample(100, 240)[1] > 0
    assert g.sample(550, 240)[1] < 0
    assert Corridor(view(depth=0.33)).capacity() == 0
    for pitch in (0.0, 15.0, -18.0):
        g = view(pitch=pitch)
        assert g.has_floor and abs(g.scale - 1) < 0.001
        assert Corridor(g).capacity() > 0.5
        assert np.allclose(camera_axes(g).T @ camera_axes(g), np.eye(3))


def test_pose_and_command_prior_are_separate_from_measurement():
    a = Pose(1.0, 2.0, math.pi / 2)
    b = a.then(Pose(1.0, 0.0, 0.3))
    assert b.x == pytest.approx(1)
    assert b.y == pytest.approx(3)
    assert np.allclose(a.to(b).values(), (1, 0, 0.3))
    assert a.inverse().then(a).length < 1e-6
    forward = stride(0.8, 0.2, 0.55)
    prior = motion_prior(forward)
    assert prior.length == pytest.approx(0.55)
    assert prior.bearing == pytest.approx(0.2)
    assert motion_prior(stride(0.4, math.pi / 2, 0.55)).yaw == pytest.approx(math.pi / 2)
    estimate = integrate(view(), view(), forward)
    assert estimate.method == "prior" and not estimate.reliable


def test_pnp_reconstructs_motion_of_known_camera(monkeypatch):
    a, b = view(floor=False), view(floor=False)
    v, u = np.indices(SHAPE)
    a.depth = 1.8 + 0.34 * np.sin(u / 17.0) + 0.63 * np.cos(v / 26.0)
    rng = np.random.default_rng(71)
    indices = np.column_stack(
        (rng.integers(12, SHAPE[1] - 12, size=180), rng.integers(10, SHAPE[0] - 10, size=180))
    )
    pixels = (indices * STRIDE).astype("f")
    z = a.depth[indices[:, 1], indices[:, 0]]
    cloud = np.column_stack(((pixels[:, 0] - CX) * z / F, (pixels[:, 1] - CY) * z / F, z))
    move = np.array([0.33, 0.06, 0])
    moved = cloud - move @ camera_axes(a)
    points = moved @ K.T
    new = (points[:, :2] / points[:, 2:]).astype("f")
    new[:19] = new[::-1][:19]
    monkeypatch.setattr(geometry, "correspondence", lambda *_: (pixels, new))
    estimate = relative_pose(a, b)
    assert estimate.reliable and 145 < estimate.inliers < 180
    assert np.allclose(estimate.delta.values(), move, atol=1e-3)


def test_instance_grounding_does_not_grant_actuation():
    raw = Frame("abc", 3, 0.06, b"jpeg")

    class Service:
        def _call(self, messages, limit):
            assert limit == 150
            return '{"status":"match","point":[81,555],"opening":null,"confidence":0.9,"reason":"近处一张椅子。"}'

    result = locate(Service(), "chair", raw)
    assert result.visible and result.evidence_frame_ids == ("abc",)
    service = Service()
    service._call = lambda *_args, **_kwargs: '{"action":"turn","confidence":1}'
    rejected = locate(service, "chair", raw)
    assert not rejected.visible and rejected.error and not rejected.evidence_frame_ids


def test_saved_route_needs_new_view_before_stopping():
    t = Trail()
    t.route = [SimpleNamespace(pose=Pose(x=x)) for x in (0.0, 0.5, 1.0)]
    t.pose = Pose(1.0, 0.0, 0.0)
    t.free = Corridor(view())
    plan = ReturnPlan(t)
    a, why = plan.next(t, 0.55)
    assert why == "home_align" and abs(motion_prior(a).yaw) == pytest.approx(math.pi / 2)
    t.pose = Pose(0.81, 0.0, math.pi)
    command, why = plan.next(t, 0.55)
    assert why == "home_waypoint"
    assert motion_prior(command).length <= 0.551
    t.pose = Pose(0.25, 0.0, 0.0)
    assert plan.next(t, 0.55) == (None, "home_check")
    t.anchor_match = True
    assert plan.next(t, 0.55) == ("STOP", "home_rgb_match")
