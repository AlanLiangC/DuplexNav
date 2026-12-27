"""Local geometry and relative motion inferred from RGB. No evaluator inputs.

x forward, y left, yaw counterclockwise. Distances are hypotheses. A walk
request is a motion prior when registration fails, never an arrival receipt.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field

import cv2
import numpy as np
from websockets.sync.client import connect

from nav.camera import (
    CX,
    CY,
    PROTOCOL,
    RAY_X,
    RAY_Y,
    SHAPE,
    STRIDE,
    F,
    K,
    decode,
    perspective,
    rectify,
)
from nav.lightnav import Frame
from nav.xvi_action import wrap


class DepthClient:
    """One private socket per policy. Only the current head image crosses it."""

    def __init__(self, endpoint=None, *, timeout=7):
        self.endpoint = endpoint or os.getenv("DUPLEX_DEPTH_URL", "ws://127.0.0.1:8094")
        self.ws = None
        self.timeout = timeout
        self.metadata = {}
        self.requests = 0
        self.elapsed_ms = 0.0

    def close(self):
        if self.ws is not None:
            link, self.ws = self.ws, None
            link.close()

    def estimate(self, frame: Frame):
        start = time.monotonic()
        self.requests += 1
        try:
            if self.ws is None:
                self.ws = connect(
                    self.endpoint, open_timeout=4, close_timeout=1, proxy=None, compression=None
                )
                self.metadata = json.loads(self.ws.recv(timeout=3))
                if self.metadata.get("protocol") != PROTOCOL:
                    raise ValueError("unexpected depth service protocol")
            self.ws.send(frame.jpeg)
            gray = cv2.cvtColor(rectify(frame.jpeg), cv2.COLOR_BGR2GRAY)
            d, n = decode(self.ws.recv(timeout=self.timeout))
            return Ground(
                frame.observation_id,
                gray,
                d,
                n,
                float(frame.pitch_deg or 0),
                (time.monotonic() - start) * 1000,
            )
        except Exception:
            self.close()
            raise
        finally:
            self.elapsed_ms += (time.monotonic() - start) * 1000


# G1+ head approximately 1.25 m above the support plane at neutral pitch.
# Position and pitch can vary during a walk. Use a local estimate when possible.
NOMINAL_HEIGHT = 1.25
LENS_AHEAD = 0.09


@dataclass
class Ground:
    id: str
    gray: np.ndarray = field(repr=False)
    depth: np.ndarray = field(repr=False)
    normal: np.ndarray = field(repr=False)
    head_deg: float
    latency_ms: float
    features: tuple | None = field(default=None, repr=False)

    def __post_init__(self):
        d, n = self.depth, self.normal
        if d.shape != SHAPE or n.shape != (*SHAPE, 3):
            raise ValueError("unexpected monocular geometry shape")
        # SDK head pitch is relative to the 25-degree downward neutral camera.
        nominal = math.radians(25 - self.head_deg)
        down = d * (math.sin(nominal) + RAY_Y * math.cos(nominal))
        nz = -n[..., 1] * math.cos(nominal) - n[..., 2] * math.sin(nominal)
        flat = (nz > 0.945) & (down > 1.01) & (down < 1.62) & (d < 5)
        self.scale, self.angle, self.has_floor = 1.0, nominal, False
        if np.count_nonzero(flat) >= 230:
            threshold = np.quantile(down[flat], 0.80)
            support = flat & (np.abs(down - threshold) < 0.13)
            if support.sum() >= 210:
                tilt = np.arctan2(-n[..., 2][support], -n[..., 1][support])
                delta = np.clip(np.median(tilt) - nominal, -0.078, 0.078)
                self.angle = nominal + float(delta) * 0.75
                down = d * (math.sin(self.angle) + RAY_Y * math.cos(self.angle))
                level = float(np.median(down[support]))
                self.scale = float(np.clip(NOMINAL_HEIGHT / level, 0.80, 1.23))
                self.has_floor = True
        self.depth = d * self.scale
        self.cos, self.sin = math.cos(self.angle), math.sin(self.angle)
        self.forward = LENS_AHEAD + self.depth * (self.cos - RAY_Y * self.sin)
        self.left = -RAY_X * self.depth
        self.height = NOMINAL_HEIGHT - down * self.scale
        self.valid = (self.depth > 0.18) & (self.depth < 7.5) & (self.forward > 0.09)
        self.floor = self.valid & (nz > 0.89) & (np.abs(self.height) < 0.14) & self.has_floor
        self.solid = self.valid & (self.height > 0.13) & (self.height < 1.55) & ~self.floor

    def sample(self, x, y):
        """Distance at a raw observation pixel. Reject points beyond our crop."""
        u, v = perspective(x, y)
        j, i = round(float(u) / STRIDE), round(float(v) / STRIDE)
        if not 1 <= i < SHAPE[0] - 1 or not 1 <= j < SHAPE[1] - 1:
            return None
        roi = np.s_[i - 1 : i + 2, j - 1 : j + 2]
        mask = self.valid[roi]
        if mask.sum() < 4:
            return None
        return tuple(float(np.median(a[roi][mask])) for a in (self.forward, self.left, self.height))

    def cloud(self, mask):
        return np.column_stack((self.forward[mask], self.left[mask]))

    def features_2d(self):
        if self.features is None:
            # Low contrast thresholds help on smooth, reconstructed walls.
            sift = cv2.SIFT_create(nfeatures=540, contrastThreshold=0.018)
            key, descriptors = sift.detectAndCompute(self.gray, None)
            self.features = (np.array([k.pt for k in key], np.float32).reshape(-1, 2), descriptors)
        return self.features


@dataclass(frozen=True)
class Pose:
    x: float = 0.0
    y: float = 0.0
    yaw: float = 0.0

    def transform(self, xy):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return np.asarray(xy) @ np.array([[c, s], [-s, c]]) + np.array([self.x, self.y])

    def then(self, offset: Pose):
        x, y = self.transform((offset.x, offset.y))
        return Pose(float(x), float(y), wrap(self.yaw + offset.yaw))

    def inverse(self):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return Pose(-self.x * c - self.y * s, self.x * s - self.y * c, -self.yaw)

    def to(self, other: Pose):
        return self.inverse().then(other)

    @property
    def length(self):
        return math.hypot(self.x, self.y)

    @property
    def bearing(self):
        return math.atan2(self.y, self.x)

    def values(self):
        return [round(self.x, 4), round(self.y, 4), round(self.yaw, 5)]


def motion_prior(action):
    if not isinstance(action, dict):
        return Pose()
    p = action["parameters"]
    if p.get("operation") == "turn":
        return Pose(yaw=math.radians(p["angle_deg"]))
    points = p.get("points")
    if points:
        x, y, _ = points[-1]
        end = next((q for q in reversed(points[:-1]) if math.hypot(x - q[0], y - q[1]) > 0.10), [0, 0])
        tangent = math.atan2(y - end[1], x - end[0])
        if p.get("reverse"):
            tangent = wrap(tangent + math.pi)
        # The executor tracks the tangent. Very short final segments have
        # unstable headings, so use the approach direction too.
        approach = wrap(math.atan2(y, x) + (math.pi if p.get("reverse") else 0))
        return Pose(x, y, wrap(approach + 0.58 * wrap(tangent - approach)))
    dist = p.get("distance_m", 0.0)
    return Pose(-dist if p.get("operation") == "backward" else dist)


def camera_axes(g: Ground):
    # Optical right, down, forward -> body forward, left, up.
    return np.array([[0, -g.sin, g.cos], [-1, 0, 0], [0, -g.cos, -g.sin]])


@dataclass(frozen=True)
class Estimate:
    delta: Pose
    matches: int
    inliers: int
    spread: float = 0.0
    error_px: float | None = None
    method: str = "prior"

    @property
    def reliable(self):
        return (
            self.inliers >= 14
            and self.inliers >= 0.32 * self.matches
            and self.spread >= 45
            and self.error_px is not None
            and self.error_px < 2.7
        )


def correspondence(a: Ground, b: Ground):
    old, k0 = a.features_2d()
    new, k1 = b.features_2d()
    if len(old) < 5 or len(new) < 5:
        return old[:0], new[:0]
    matcher = cv2.BFMatcher()
    fwd = matcher.knnMatch(k0, k1, k=2)
    backwards = matcher.match(k1, k0)
    pairs = [
        m for m, n in fwd if m.distance < 0.81 * n.distance and backwards[m.trainIdx].trainIdx == m.queryIdx
    ]
    return old[[m.queryIdx for m in pairs]], new[[m.trainIdx for m in pairs]]


def relative_pose(a: Ground, b: Ground) -> Estimate:
    """Robust PnP from prior-frame depth and same-episode image matches."""
    x, y = correspondence(a, b)
    return solve_motion(a, b, x, y)


def solve_motion(a: Ground, b: Ground, x, y) -> Estimate:
    """Estimate motion from consistent correspondences in perspective coordinates."""
    if len(x) < 8:
        return Estimate(Pose(), len(x), 0)
    j, i = np.rint(x / STRIDE).astype(int).T
    z = a.depth[i.clip(0, SHAPE[0] - 1), j.clip(0, SHAPE[1] - 1)]
    valid = (z > 0.24) & (z < 6.5)
    x, y, z = x[valid], y[valid], z[valid]
    if len(x) < 8:
        return Estimate(Pose(), len(x), 0)
    cloud = np.column_stack(((x[:, 0] - CX) * z / F, (x[:, 1] - CY) * z / F, z))
    ok, rvec, tvec, indices = cv2.solvePnPRansac(
        cloud,
        y,
        K,
        None,
        iterationsCount=175,
        reprojectionError=4.0,
        confidence=0.997,
        flags=cv2.SOLVEPNP_EPNP,
    )
    if not ok or indices is None or len(indices) < 7:
        return Estimate(Pose(), len(x), 0)
    ix = indices.ravel()
    rvec, tvec = cv2.solvePnPRefineLM(cloud[ix], y[ix], K, None, rvec, tvec)
    pred = cv2.projectPoints(cloud[ix], rvec, tvec, K, None)[0].reshape(-1, 2)
    error = float(np.median(np.linalg.norm(pred - y[ix], axis=1)))
    rotation = cv2.Rodrigues(rvec)[0].T
    axes = camera_axes(a)
    R = axes @ rotation @ camera_axes(b).T
    t = -(axes @ rotation @ tvec).ravel()
    yaw = math.atan2(R[1, 0], R[0, 0])
    span = float(np.linalg.norm(np.std(x[ix], axis=0)))
    dx = t[0] + LENS_AHEAD * (1 - math.cos(yaw))
    dy = t[1] - LENS_AHEAD * math.sin(yaw)
    if not np.isfinite([dx, dy, yaw, error, span]).all() or abs(t[2]) > 0.30 or R[2, 2] < 0.92:
        return Estimate(Pose(), len(x), 0)
    return Estimate(Pose(float(dx), float(dy), yaw), len(x), len(ix), span, error, "rgb_pnp")


def track_features(a: Ground, b: Ground, history) -> Estimate:
    """Track corners across RGB keyframes that overlap a single short walk.

    A missing progress frame is allowed. Keep only tracks with a small
    forward-backward error, then test their geometry independently.
    """
    src = cv2.goodFeaturesToTrack(a.gray, maxCorners=460, qualityLevel=0.006, minDistance=6)
    if src is None or len(src) < 24:
        return Estimate(Pose(), 0, 0)
    x = src.reshape(-1, 2)
    old = a.gray
    y = x.copy()
    settings = dict(
        winSize=(27, 27), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03)
    )
    for frame in [*history[-9:], None]:
        new = b.gray if frame is None else cv2.cvtColor(rectify(frame.jpeg), cv2.COLOR_BGR2GRAY)
        if frame is not None and np.mean(cv2.absdiff(old[::4, ::4], new[::4, ::4])) < 3.5:
            continue
        y0, ok, error = cv2.calcOpticalFlowPyrLK(old, new, y, None, **settings)
        y1, back, _ = cv2.calcOpticalFlowPyrLK(new, old, y0, None, **settings)
        valid = (ok.ravel() != 0) & (back.ravel() != 0) & (error.ravel() < 24)
        valid &= np.linalg.norm(y - y1, axis=1) < 1.6
        valid &= (
            (y0[:, 0] > 2) & (y0[:, 0] < new.shape[1] - 2) & (y0[:, 1] > 2) & (y0[:, 1] < new.shape[0] - 2)
        )
        old, x, y = new, x[valid], y0[valid]
        if len(y) < 20:
            return Estimate(Pose(), len(y), 0)
    estimate = solve_motion(a, b, x, y)
    if estimate.inliers < 20 or estimate.inliers < estimate.matches * 0.45:
        return Estimate(Pose(), estimate.matches, 0)
    return estimate


def integrate(a: Ground, b: Ground, action, history=None) -> Estimate:
    prior = motion_prior(action)
    if prior.length < 0.01 and abs(prior.yaw) > 0.8:
        return Estimate(prior, 0, 0)
    rgb = relative_pose(a, b)
    if history is not None and prior.length > 0.08 and not rgb.reliable:
        flow = track_features(a, b, history)
        # Low-texture foreground often stays stationary despite a moving
        # background. Do not use a short, coherent track as a range sensor
        # unless it agrees with the expected displacement scale.
        if flow.reliable and abs(flow.delta.length - prior.length) < 0.16:
            rgb = flow
    if not rgb.reliable:
        return Estimate(prior, rgb.matches, rgb.inliers, rgb.spread, rgb.error_px)
    d = rgb.delta
    rotation_error = wrap(d.yaw - prior.yaw)
    if (
        abs(rotation_error) > 0.73
        or d.length > prior.length + 0.3
        or (d.length > 0.15 and prior.length > 0.15 and abs(wrap(d.bearing - prior.bearing)) > 1.25)
    ):
        return Estimate(prior, rgb.matches, rgb.inliers, rgb.spread, rgb.error_px)
    # A clear discrepancy (especially no observed parallax) can be a blocked
    # step. Keep the visual measurement in that case. Never replay a path.
    weight = 0.88 if abs(d.length - prior.length) > 0.13 else 0.5
    delta = Pose(
        prior.x + weight * (d.x - prior.x),
        prior.y + weight * (d.y - prior.y),
        wrap(prior.yaw + rotation_error * (0.90 if prior.length > 0.01 else 0.12)),
    )
    return Estimate(delta, rgb.matches, rgb.inliers, rgb.spread, rgb.error_px, "fused")
