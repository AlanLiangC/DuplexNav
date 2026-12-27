"""Camera rays for the optional monocular geometry experiment.

Only nominal FoV and size are known. Approximate the fisheye by an equidistant
lens and use a slightly cropped perspective image for metric prediction.
Camera and base estimates are local to the current run, never SDK truth.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

HEIGHT, WIDTH = 336, 448
HFOV = 100.0
F = WIDTH / (2 * math.tan(math.radians(HFOV / 2)))
CX, CY = (WIDTH - 1) / 2, (HEIGHT - 1) / 2
K = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1]], np.float64)
FX_FISH = 320 / math.radians(55)
FY_FISH = 240 / math.radians(40)
STRIDE = 2
SHAPE = (HEIGHT // STRIDE, WIDTH // STRIDE)
PROTOCOL = "duplex.moge.v1"


def perspective(x, y):
    """Map raw pixels to virtual perspective pixels, unclamped."""
    a, b = (x - 319.5) / FX_FISH, (y - 239.5) / FY_FISH
    r = np.hypot(a, b)
    scale = F * np.tan(r) / np.maximum(1e-8, r)
    return a * scale + CX, b * scale + CY


def raw_pixels(x, y):
    u, v = x - CX, y - CY
    r = np.hypot(u, v)
    scale = np.arctan2(r, F) / np.maximum(1e-8, r)
    return 319.5 + FX_FISH * u * scale, 239.5 + FY_FISH * v * scale


_V, _U = np.indices((HEIGHT, WIDTH), dtype=np.float32)
MAP_X, MAP_Y = (m.astype(np.float32) for m in raw_pixels(_U, _V))
RAY_X = (_U[::STRIDE, ::STRIDE] - CX) / F
RAY_Y = (_V[::STRIDE, ::STRIDE] - CY) / F


def rectify(jpeg: bytes):
    bgr = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if bgr is None or bgr.shape != (480, 640, 3):
        raise ValueError("expected 640 x 480 G1+ RGB")
    return cv2.remap(bgr, MAP_X, MAP_Y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def encode(depth, normals):
    depth = np.nan_to_num(depth[::STRIDE, ::STRIDE], nan=0, posinf=0, neginf=0)
    normals = np.nan_to_num(normals[::STRIDE, ::STRIDE], nan=0, posinf=0, neginf=0)
    if depth.shape != SHAPE or normals.shape != (*SHAPE, 3):
        raise ValueError("unexpected model resolution")
    d = np.clip(np.rint(depth * 1000), 0, 65535).astype("<u2")
    n = np.rint(127 * normals.clip(-1, 1)).astype(np.int8)
    return d.tobytes() + n.tobytes()


def decode(raw):
    count = SHAPE[0] * SHAPE[1]
    if not isinstance(raw, bytes) or len(raw) != count * 5:
        raise ValueError("invalid monocular response")
    depth = np.frombuffer(raw, "<u2", count=count).reshape(SHAPE).astype(np.float32) / 1000
    normal = np.frombuffer(raw, np.int8, offset=count * 2).reshape((*SHAPE, 3)).astype(np.float32) / 127
    return depth, normal
