"""Authenticated ABotN endpoints. Keep Home10 task IDs and control channels separate."""

import asyncio
import csv
import os
import subprocess
import sys
from functools import lru_cache
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import Field

from adapters.abotn.catalog import PYTHON, SPLITS, catalog
from contracts.messages import StrictModel
from evaluation import abotn, runner
from gateway.access import controller
from gateway.manager import ACTIVE, Manager
from gateway.store import ID
from memory.journal import load, save

Split = Literal["outdoor", "indoor", "poi"]
MEDIA = {"playback.mp4", "trajectory.csv", "result.json", "decisions.jsonl", "events.jsonl"}


class Launch(StrictModel):
    split: Split
    index: int = Field(strict=True, ge=1, le=10000)


def find(base, name):
    if not ID.fullmatch(name):
        raise HTTPException(404, "无此 ABotN 运行")
    folder = base / name
    if folder.is_symlink() or not (folder / "manifest.json").is_file():
        raise HTTPException(404, "无此 ABotN 运行")
    return folder


def history(base):
    items = []
    for path in base.glob("*/manifest.json"):
        root = path.parent
        if not ID.fullmatch(root.name) or root.is_symlink() or path.is_symlink():
            continue
        status = load(root / "status.json", {})
        if not status:
            continue
        meta = load(path)
        first = meta["selection"][0]
        items.append(
            dict(
                id=root.name,
                created=meta["created"],
                split=first["split"],
                index=first["index"],
                status=status["status"],
                scored=status.get("scored", 0),
                selected=len(meta["selection"]),
                current=status.get("current"),
                reason=status.get("reason"),
            )
        )
    return sorted(items, key=lambda r: r["created"], reverse=True)


def completed(base, name):
    root = find(base, name)
    if load(root / "status.json", {}).get("status") != "completed":
        raise HTTPException(409, "评测结果尚未完成核验")
    return root


def routes(manager: Manager):
    router = APIRouter(prefix="/v1/abotn")
    base = manager.base / "abotn"

    @lru_cache(maxsize=1)
    def tasks():
        return {
            s: [dict(index=t.index, scene=t.scene, task=t.task, poi=t.poi) for t in catalog(s)]
            for s in SPLITS
        }

    @router.get("/catalog")
    def listing():
        try:
            return tasks()
        except FileNotFoundError as exc:
            raise HTTPException(503, "未找到 ABotN 标注，请核对 ABOTN_DATASET_ROOT") from exc

    @router.get("/runs")
    def runs():
        return history(base)

    @router.get("/runs/{name}")
    def detail(name: str):
        root = completed(base, name)
        with (root / "results.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        return dict(rows=rows, **load(root / "analysis.json"))

    @router.get("/runs/{name}/{split}/{index}/{file}")
    def media(name: str, split: Split, index: int, file: str):
        root = completed(base, name)
        if file not in MEDIA:
            raise HTTPException(404, "文件不可用")
        for task in load(root / "manifest.json")["selection"]:
            if (task["split"], task["index"]) != (split, index):
                continue
            path = root / split / task["scene"] / task["task"] / file
            if path.resolve() != path or not path.is_file():
                break
            return FileResponse(path)
        raise HTTPException(404, "任务未纳入这次评测")

    @router.post("/runs", status_code=202)
    async def start(spec: Launch, request: Request, x_duplex_tab: Annotated[str, Header()]):
        controller(request.state.user, x_duplex_tab)
        async with manager.start_lock:
            if any(r["status"] in ACTIVE for r in await asyncio.to_thread(history, base)):
                raise HTTPException(409, "已有 ABotN 评测正在运行")
            health = await manager.health.check(refresh=True)
            if not health["services"].get("nav"):
                raise HTTPException(503, "请先运行 bash scripts/stack.sh up nav")
            if not PYTHON.is_file():
                raise HTTPException(503, "渲染环境不可用，请检查 AL_WALKER_ROOT 和 ABOTN_PYTHON")
            root = base / ("web-" + uuid4().hex[:12])
            try:
                selection = await asyncio.to_thread(abotn.select, spec.split, [spec.index])
                await asyncio.to_thread(selection[0].check_resources)
                await asyncio.to_thread(abotn.create, root, selection, 0.55)
            except ValueError as exc:
                raise HTTPException(422, "任务编号超出分集范围") from exc
            except OSError as exc:
                raise HTTPException(503, "请核对 ABotN 资源路径和项目存储") from exc
            cmd = [
                sys.executable,
                "-u",
                "-m",
                "evaluation.runner",
                "abotn",
                "resume",
                "--name",
                root.name,
                "--gpu",
                os.getenv("ABOTN_GPU", str(manager.gpus[0])),
            ]
            try:
                with (root / "console.log").open("ab") as log:
                    proc = await asyncio.to_thread(
                        subprocess.Popen,
                        cmd,
                        cwd=runner.ROOT,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
            except OSError as exc:
                save(root / "status.json", dict(status="failed", reason="启动失败", updated=runner.now()))
                raise HTTPException(500, "运行器启动失败") from exc
            manager.processes[root] = proc
            manager.spawn(manager.supervise(root, proc))
            return {"id": root.name}

    return router
