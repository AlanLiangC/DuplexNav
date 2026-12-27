"""GPU and protocol probe using *static* preview images, outside all scored runs."""

import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path

from brain.vision import Vision
from evaluation.catalog import episode, preview
from memory.journal import save
from nav.lightnav import Frame, Navigator
from nav.xvi_action import fit_prefix


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=("nav", "vision"))
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--camera", default="fisheye")
    parser.add_argument("--episodes", default="1,235,288,341,365,370")
    args = parser.parse_args()
    out = Path("artifacts/verification")
    out.mkdir(exist_ok=True, parents=True)
    rows = []
    nav = Navigator(camera=args.camera, timeout=100)
    vision = Vision(timeout=60)
    for n in map(int, args.episodes.split(",")):
        rgb = preview(n)
        instruction = episode(n)["instruction"]
        if args.service == "nav":
            nav.reset("protocol-test", instruction)
        for i in range(args.repeats):
            frame = Frame(f"static-preview-{n}-{i}", i * 5, i / 10, rgb)
            start = time.monotonic()
            if args.service == "nav":
                prediction = nav.predict(frame)
                data = dict(
                    **asdict(prediction),
                    action="STOP" if prediction.stop else fit_prefix(prediction.points),
                )
            else:
                ev = vision.inspect(
                    "这张图中有哪些可以帮助定位的家具或物品？能否确认它们的颜色和相对位置？", [frame]
                )
                if ev.error:
                    raise RuntimeError(ev.error)
                data = asdict(ev)
            row = dict(
                number=n,
                source="static_preview",
                input_bytes=len(rgb),
                repeat=i,
                elapsed_ms=(time.monotonic() - start) * 1e3,
                output=data,
            )
            print(json.dumps(row, ensure_ascii=False)[:340], flush=True)
            rows.append(row)
        nav.close()
        save(out / f"probe-{args.service}.json", rows)
    vision.close()


if __name__ == "__main__":
    main()
