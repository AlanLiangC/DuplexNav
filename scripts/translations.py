"""Build an optional Chinese display layer. Only the UI opens this file."""

import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from brain.vision import Vision
from evaluation.catalog import catalog
from memory.journal import load, save

DEST = Path(os.getenv("DUPLEX_LOCAL", ".local")) / "display_zh.json"


def translate(item: dict):
    engine = Vision(timeout=45)
    try:
        reply = engine._call(
            [
                {
                    "role": "system",
                    "content": "Translate the navigation instruction to succinct natural Simplified "
                    "Chinese. Preserve all visual attributes, quantities, spatial relations and order of stops. "
                    "Do not answer the request. Return only the translation, without labels or quotes.",
                },
                {"role": "user", "content": item["instruction"]},
            ],
            limit=300,
        )
        if not re.search(r"[\u4e00-\u9fff]", reply) or len(reply) > 650 or "<" in reply:
            raise ValueError("invalid translation")
        return reply.strip('"“”')
    finally:
        engine.close()


def main():
    index = catalog()
    data = load(DEST, {})
    if data.get("fingerprint") != index["fingerprint"]:
        data = dict(fingerprint=index["fingerprint"], source="Qwen3.8-27B", values={})
    values = data["values"]
    with ThreadPoolExecutor(6) as pool:
        jobs = {
            pool.submit(translate, item): str(item["number"])
            for item in index["episodes"]
            if not item.get("instruction_zh") and str(item["number"]) not in values
        }
        for future in as_completed(jobs):
            n = jobs[future]
            try:
                values[n] = future.result()
            except Exception as exc:
                print("failed", n, exc, flush=True)
                continue
            save(DEST, data)
            if len(values) % 25 == 0:
                print("translated", len(values), flush=True)
    missing = [
        r["number"] for r in index["episodes"] if not (r["instruction_zh"] or str(r["number"]) in values)
    ]
    print("missing", missing)
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
