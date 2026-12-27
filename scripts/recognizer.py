"""Loopback-only final transcript verifier. All audio stays in a bounded RAM window."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from collections import deque
from http import HTTPStatus
from pathlib import Path

import numpy as np
import torch
from qwen_asr import Qwen3ASRModel
from silero_vad import VADIterator, load_silero_vad
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from brain.transcript import consensus, windows

RATE = 16000
PACKET = 1280
BLOCK = 512
MAX_SECONDS = 17


class VoiceActivity:
    """Predict 32 ms blocks, preserve consonants before detection and trim trailing silence."""

    def __init__(self, model, quiet_ms, *, adaptive=True):
        self.vad = VADIterator(
            model,
            threshold=0.42,
            sampling_rate=RATE,
            min_silence_duration_ms=quiet_ms,
            speech_pad_ms=192,
        )
        self.buffer = np.empty(0, dtype=np.float32)
        self.base = self.position = self.span = 0
        self.onset = None
        self.cut = False
        self.quiet_ms = quiet_ms
        self.adaptive = adaptive
        self.ambient = deque(maxlen=64)
        self.noisy = False
        self.last_end = 0

    def feed(self, pcm):
        if not isinstance(pcm, bytes) or len(pcm) != 2 * PACKET:
            raise ValueError("expected 80 ms PCM")
        self.buffer = np.concatenate([self.buffer, np.frombuffer(pcm, "<i2").astype("f") / 32768])
        while len(self.buffer) - (self.position - self.base) >= BLOCK:
            i = self.position - self.base
            block = self.buffer[i : i + BLOCK]
            if self.adaptive and self.onset is not None:
                # A reverberant room can split a mid-sentence correction.
                # Keep the barge-in signal immediate, but wait for a clear
                # end of turn before sending any movement command.
                quiet = self.quiet_ms
                if self.noisy:
                    quiet = max(quiet, 1664)
                elif self.vad.temp_end and self.vad.temp_end - self.onset < 0.40 * RATE:
                    quiet = max(quiet, 1216)
                self.vad.min_silence_samples = quiet * RATE / 1000
            event = self.vad(torch.from_numpy(block))
            self.position += BLOCK
            if event and "start" in event:
                self.span += 1
                self.onset = max(event["start"], self.base)
                self.noisy = (
                    self.adaptive
                    and len(self.ambient) >= 6
                    and bool(np.quantile(self.ambient, 0.25) > 0.0028)
                )
                yield dict(type="speech.begin", span=self.span, at_ms=self.onset // 16), None
            elif not event and self.onset is None and not self.cut:
                self.ambient.append(float(np.sqrt(np.mean(block * block))))
            if self.onset is not None and self.position - self.onset > MAX_SECONDS * RATE:
                # A truncated utterance is never a command.
                self.onset = None
                self.cut = True
                yield dict(type="speech.rejected", reason="too_long", span=self.span), None
            if event and "end" in event:
                if self.onset is not None and not self.cut:
                    end = min(self.position, event["end"])
                    # Keep reported VAD boundaries stable. In higher noise,
                    # include extra pre-roll for low-energy stop consonants.
                    pad = (352 if end - self.onset < RATE * 1.1 else 128) * 16 if self.noisy else 0
                    left = max(self.base, self.last_end, self.onset - pad)
                    right = min(self.position, end + pad)
                    samples = self.buffer[left - self.base : right - self.base].copy()
                    data = dict(
                        type="speech.end", span=self.span, from_ms=self.onset // 16, until_ms=end // 16
                    )
                    duration = end - self.onset
                    self.onset = None
                    self.last_end = right
                    if duration >= RATE * 0.46:
                        yield data, samples
                    else:
                        yield dict(type="speech.rejected", reason="too_short", span=self.span), None
                self.cut = False
        keep = self.onset - RATE // 2 if self.onset is not None else self.position - RATE
        if keep - self.base >= RATE:
            self.buffer = self.buffer[keep - self.base :].copy()
            self.base = keep


class Recognizer:
    def __init__(self, directory):
        self.asr = Qwen3ASRModel.from_pretrained(
            directory,
            device_map="cuda:0",
            dtype=torch.bfloat16,
            max_inference_batch_size=3,
            max_new_tokens=128,
            attn_implementation="sdpa",
        )
        self.vad = load_silero_vad(onnx=True)
        self.busy = False
        self.done = self.rejected = 0
        self.last_ms = None
        self.warm()

    @torch.inference_mode()
    def transcribe(self, data):
        hypotheses = self.asr.transcribe(audio=[(x, RATE) for x in windows(data)], language="Chinese")
        return consensus([hyp.text for hyp in hypotheses])

    def warm(self):
        self.transcribe(np.zeros(RATE, dtype=np.float32))
        self.vad(torch.zeros(BLOCK), RATE)
        self.vad.reset_states()

    def status(self, connection, request):
        if request.path == "/status":
            body = dict(
                ready=True,
                active=self.busy,
                model="Qwen3-ASR-1.7B",
                short_turn="three_pad_consensus",
                done=self.done,
                rejected=self.rejected,
                latency_ms=self.last_ms,
            )
            return connection.respond(HTTPStatus.OK, json.dumps(body))
        if request.path != "/":
            return connection.respond(HTTPStatus.NOT_FOUND, "unknown path")
        if self.busy:
            return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, "busy")

    async def session(self, ws, quiet_ms):
        if self.busy:
            await ws.close(1013)
            return
        self.busy = True
        tasks = asyncio.Queue(maxsize=2)
        lock = asyncio.Lock()

        async def send(data):
            async with lock:
                await asyncio.wait_for(ws.send(json.dumps(data, ensure_ascii=False)), 3)

        async def speak():
            while True:
                event, data = await tasks.get()
                start = time.monotonic()
                text = await asyncio.to_thread(self.transcribe, data)
                self.last_ms = round((time.monotonic() - start) * 1000, 2)
                if not text:
                    self.rejected += 1
                    await send(
                        dict(event, type="speech.rejected", reason="uncertain", latency_ms=self.last_ms)
                    )
                    continue
                self.done += 1
                await send(dict(event, type="speech.final", text=text, latency_ms=self.last_ms))

        async def audio():
            detector = VoiceActivity(self.vad, quiet_ms)
            await send(dict(type="asr.ready", model="Qwen3-ASR-1.7B", sample_rate=RATE))
            async for pcm in ws:
                for event, data in detector.feed(pcm):
                    if data is not None and tasks.full():
                        self.rejected += 1
                        await send(dict(type="speech.rejected", span=event["span"], reason="overload"))
                        continue
                    await send(event)
                    if data is not None:
                        tasks.put_nowait((event, data))

        workers = [asyncio.create_task(audio()), asyncio.create_task(speak())]
        try:
            finished, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                task.result()
        except (ConnectionClosed, TimeoutError, ValueError):
            pass
        finally:
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            self.vad.reset_states()
            self.busy = False


async def main(args):
    import functools
    import logging
    from concurrent.futures import ThreadPoolExecutor

    # A previous disconnect must not start an overlapping CUDA generation.
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
    logging.getLogger("transformers").setLevel(logging.ERROR)
    torch.set_num_threads(2)
    service = Recognizer(args.model)
    async with serve(
        functools.partial(service.session, quiet_ms=args.quiet_ms),
        "127.0.0.1",
        args.port,
        process_request=service.status,
        compression=None,
        max_size=4096,
        max_queue=24,
        close_timeout=2,
    ):
        print(f"ready · final transcripts · 127.0.0.1:{args.port}", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument(
        "--model", default=str(Path(os.getenv("DUPLEX_LOCAL", ".local")) / "models" / "Qwen3-ASR-1.7B")
    )
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--quiet-ms", type=int, default=960)
    asyncio.run(main(p.parse_args()))
