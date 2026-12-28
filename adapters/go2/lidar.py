"""Foxy PointCloud2 reader. Separate process for ROS's own DDS runtime and Python."""

import argparse
import json
import math
import sys
import time

import numpy as np

from adapters.go2.control import SCAN_TTL, SECTORS


def rotation(rpy):
    (sr, sp, sy), (cr, cp, cy) = np.sin(rpy), np.cos(rpy)
    return np.array(
        [
            [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
            [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
            [-sp, cp * sr, cp * cr],
        ],
        dtype=np.float32,
    )


def cloud(msg, calibration):
    """Return minimum planar distance for 10° sectors, starting at body +X, CCW."""
    fields = {f.name: f for f in msg.fields}
    offsets = []
    for name in "xyz":
        f = fields[name]
        if f.datatype != 7 or f.count != 1 or not 0 <= f.offset <= msg.point_step - 4:
            raise ValueError("requires float32 xyz")
        offsets.append(f.offset)
    if not (0 < msg.width * msg.height <= 2_000_000 and msg.row_step >= msg.width * msg.point_step):
        raise ValueError("invalid point cloud layout")
    fmt = ">f4" if msg.is_bigendian else "<f4"
    coords = np.stack(
        [
            np.ndarray(
                (msg.height, msg.width),
                fmt,
                buffer=msg.data,
                offset=offset,
                strides=(msg.row_step, msg.point_step),
            )
            for offset in offsets
        ],
        axis=-1,
    )
    xyz = coords.reshape((-1, 3))
    xyz = xyz[np.all(np.isfinite(xyz), axis=1) & np.any(xyz != 0, axis=1)]
    if calibration:
        xyz = xyz @ rotation(calibration["rpy_rad"]).T + np.asarray(calibration["xyz_m"], dtype=np.float32)
        z0, z1 = calibration["height_band_m"]
        xyz = xyz[(xyz[:, 2] >= z0) & (xyz[:, 2] <= z1)]
    a = np.arctan2(xyz[:, 1], xyz[:, 0])
    sectors = np.floor(a * SECTORS / (2 * math.pi) + 0.5).astype(int) % SECTORS
    out = np.full(SECTORS, np.inf)
    np.minimum.at(out, sectors, np.hypot(xyz[:, 0], xyz[:, 1]))
    return [round(min(v, 100.0), 3) if math.isfinite(v) else None for v in out]


def validate(c):
    if not c.get("frame") or not isinstance(c["frame"], str):
        raise ValueError("set exact lidar frame")
    for key, n in [("rpy_rad", 3), ("xyz_m", 3), ("height_band_m", 2)]:
        if len(c[key]) != n or any(type(x) not in (float, int) or not math.isfinite(x) for x in c[key]):
            raise ValueError("calibration missing: " + key)
    lo, hi = c["height_band_m"]
    if not (0 <= lo <= 0.15 and 0.45 <= hi <= 2 and max(map(abs, c["xyz_m"])) <= 1):
        raise ValueError("check floor-centred calibration")
    return c


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("topic")
    parser.add_argument("--calibration")
    args = parser.parse_args()
    config = validate(json.loads(args.calibration)) if args.calibration else None
    import rclpy
    from rclpy.qos import QoSProfile, QoSReliabilityPolicy
    from sensor_msgs.msg import PointCloud2

    rclpy.init(args=[])
    node = rclpy.create_node("duplex_go2_cloud")
    last = 0.0

    def observe(msg):
        nonlocal last
        stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        stamp = stamp_ns * 1e-9
        received_ns = time.monotonic_ns()
        now = received_ns * 1e-9
        frame = msg.header.frame_id
        aligned = bool(config and frame == config["frame"])
        age = time.time() - stamp
        valid = aligned and stamp > last and 0 <= age < SCAN_TTL
        last = max(stamp, last)
        try:
            ranges = cloud(msg, config if aligned else None)
        except (KeyError, TypeError, ValueError, IndexError, BufferError) as exc:
            print("LiDAR layout:", exc, file=sys.stderr)
            valid, ranges = False, []
        print(
            json.dumps(
                dict(
                    t=now - age if valid else now,
                    frame=frame,
                    valid=valid,
                    ranges=ranges,
                    source_age_s=age,
                    stamp_ns=stamp_ns,
                    received_ns=received_ns,
                ),
                allow_nan=False,
            ),
            flush=True,
        )

    node.create_subscription(
        PointCloud2, args.topic, observe, QoSProfile(depth=1, reliability=QoSReliabilityPolicy.BEST_EFFORT)
    )
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
