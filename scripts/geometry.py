"""Optional RGB-only MoGe-2 depth and normal estimator, bound to loopback."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import torch
from moge.model.v2 import MoGeModel
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from nav.camera import HFOV, PROTOCOL, encode, rectify


class Estimator:
    def __init__(self, path, tokens):
        torch.set_num_threads(2)
        cv2.setNumThreads(1)
        self.net = MoGeModel.from_pretrained(path).to("cuda:0").eval()
        self.tokens = tokens
        self.count = 0

    @torch.inference_mode()
    def __call__(self, jpeg):
        picture = rectify(jpeg)
        data = (
            torch.from_numpy(cv2.cvtColor(picture, cv2.COLOR_BGR2RGB)).cuda().permute(2, 0, 1).float() / 255
        )
        out = self.net.infer(data, num_tokens=self.tokens, fov_x=HFOV, use_fp16=True)
        result = encode(out["depth"].cpu().numpy(), out["normal"].cpu().numpy())
        self.count += 1
        return result


async def run(args):
    queue = ThreadPoolExecutor(max_workers=1, thread_name_prefix="monocular")
    loop = asyncio.get_running_loop()
    start = time.monotonic()
    engine = await loop.run_in_executor(queue, Estimator, args.model, args.tokens)
    sample = cv2.imencode(".jpg", np.full((480, 640, 3), 135, dtype=np.uint8))[1].tobytes()
    await loop.run_in_executor(queue, engine, sample)
    print(f"ready in {time.monotonic() - start:.2f}s, {args.tokens} tokens", flush=True)
    limit = asyncio.Semaphore(16)

    async def handler(ws):
        try:
            await ws.send(
                json.dumps(dict(protocol=PROTOCOL, model=args.model.parent.name, tokens=args.tokens))
            )
            async for jpeg in ws:
                if not isinstance(jpeg, bytes) or not jpeg.startswith(b"\xff\xd8"):
                    await ws.close(4400, "Expected JPEG")
                    return
                async with limit:
                    raw = await loop.run_in_executor(queue, engine, jpeg)
                await ws.send(raw)
        except ValueError:
            await ws.close(4400, "Invalid image")
        except ConnectionClosed:
            return

    async with serve(handler, "127.0.0.1", args.port, compression=None, max_size=1024**2, max_queue=2):
        await asyncio.Future()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=int(os.getenv("MOGE_PORT", "8094")))
    p.add_argument("--tokens", type=int, default=900)
    p.add_argument(
        "--model",
        type=Path,
        default=Path(os.getenv("DUPLEX_LOCAL", ".local")) / "models/moge-2-vitl-normal/model.pt",
    )
    asyncio.run(run(p.parse_args()))
