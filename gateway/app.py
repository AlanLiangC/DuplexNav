"""Private DuplexNav control plane. Start one worker on loopback."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from brain.intents import classify, plan_stages
from contracts.messages import Command, Intent, Mode, Profile, RunSpec, StrictModel
from evaluation import runner
from gateway import abotn, channel, go2, store
from gateway.access import COOKIE, TTL, Access, controller, instance_proof, same_origin, secret
from gateway.manager import Manager
from gateway.media import Media, Offer
from gateway.services import Health
from memory.journal import load


class Login(StrictModel):
    key: str = Field(max_length=150)


def create_app(*, key=None, static_root: Path | None = None):
    gpus = [int(i) for i in os.getenv("DUPLEX_SIM_GPUS", "0").split(",")]
    if not gpus or min(gpus) < 0:
        raise ValueError("invalid GPU selection")
    access = Access(key or secret(runner.LOCAL / "console.key"))
    manager = Manager(runner.RUNS, gpus, Health(gpus))
    media = Media()
    robot = go2.Hub(runner.RUNS)

    @asynccontextmanager
    async def lifespan(_):
        await asyncio.to_thread(manager.restore)
        watchdog = asyncio.create_task(manager.watchdog())
        try:
            yield
        finally:
            watchdog.cancel()
            await asyncio.gather(watchdog, return_exceptions=True)
            robot.detach("网关已关闭")
            await manager.close()
            await media.shutdown()

    app = FastAPI(title="DuplexNav", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.manager = manager
    app.state.access = access
    app.include_router(abotn.routes(manager))
    app.state.go2 = robot
    app.include_router(go2.routes(robot, access))

    @app.middleware("http")
    async def auth(request: Request, call_next):
        api = request.url.path.startswith("/v1/")
        if api:
            if request.method not in {"GET", "HEAD"}:
                if not same_origin(request) or (
                    request.headers.get("origin") is None
                    and request.headers.get("x-duplex-client") != "cli"
                ):
                    return JSONResponse({"detail": "只允许同源请求"}, 403)
                size = request.headers.get("content-length", "0")
                if len(size) > 12 or not size.isascii() or not size.isdigit() or int(size) > 256 * 1024:
                    return JSONResponse({"detail": "请求体过大"}, 413)
            request.state.user = access.verify(request.cookies.get(COOKIE))
            if not request.state.user and request.url.path != "/v1/login":
                headers = {"Cache-Control": "no-store"}
                if request.url.path == "/v1/health":
                    proof = instance_proof(access.key, request.headers.get("x-duplex-challenge", ""))
                    if proof:
                        headers["X-Duplex-Proof"] = proof
                return JSONResponse({"detail": "请登录后访问"}, 401, headers=headers)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; "
            "img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' ws: wss:; worker-src 'self' blob:"
        )
        if api or request.url.path in {"/", "/index.html"}:
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, exc):
        error = exc.errors()[0]
        return JSONResponse({"detail": error["msg"].removeprefix("Value error, ")[:200]}, 422)

    @app.post("/v1/login")
    async def login(request: Request, login: Login):
        token = access.login(request.client.host if request.client else "local", login.key)
        result = JSONResponse({"ok": True})
        result.set_cookie(
            COOKIE,
            token,
            httponly=True,
            samesite="strict",
            max_age=TTL,
            secure=request.url.scheme == "https"
            or os.getenv("DUPLEX_PUBLIC_ORIGIN", "").startswith("https://"),
        )
        return result

    @app.post("/v1/logout")
    async def logout(request: Request):
        access.logout(request.cookies[COOKIE])
        result = JSONResponse({"ok": True})
        result.delete_cookie(COOKIE)
        return result

    @app.get("/v1/health")
    async def health():
        return await manager.health.check()

    @app.get("/v1/episodes")
    def episodes(scene: str | None = None, family: str | None = None, q: str = ""):
        return store.episodes(scene, family, q)

    @app.get("/v1/episodes/{n}/preview")
    def preview(n: int, small: bool = False):
        data, mime = store.picture(n, small)
        return Response(data, media_type=mime)

    @app.get("/v1/runs")
    def runs():
        return {"runs": store.listing(manager.base)}

    def find(run_id):
        return store.locate(manager.base, run_id)

    @app.get("/v1/comparisons")
    def compare_runs(a: str, b: str):
        return store.pair_statistics(find(a), find(b))

    @app.post("/v1/turns/preview")
    def preview_turn(command: Command, policy_profile: Profile = Profile.DUPLEX):
        """Resolve a draft locally. No run, model request, command or log is created."""
        if command.kind == "point" or policy_profile == Profile.ORACLE:
            raise HTTPException(422, "出发前指令仅限交互实验")
        decision = classify(command)
        if decision.reference:
            raise HTTPException(422, "当前没有观察记录。出发前请写下具体目标。")
        plans = decision.intent in {Intent.INTERRUPT, Intent.APPEND, Intent.REPLACE}
        allowed = plans or decision.intent in {Intent.QUERY, Intent.MONITOR, Intent.HOLD}
        resolved = Command(kind=decision.intent.value, text=decision.text, event_id=command.event_id)
        return {
            "intent": decision.intent,
            "command": resolved if allowed else None,
            "stages": plan_stages(decision.text, explicit_visits=policy_profile == Profile.SPATIAL)
            if plans
            else [],
        }

    @app.post("/v1/runs", status_code=202)
    async def create(request: Request, spec: RunSpec, x_duplex_tab: Annotated[str, Header()]):
        identity = controller(request.state.user, x_duplex_tab)
        root = await manager.create(spec, identity)
        return {
            "run_id": root.name,
            "status": store.compact(root)["status"],
            "control": manager.owned(root, identity),
        }

    @app.get("/v1/runs/{run_id}")
    def detail(
        run_id: str,
        episode: int | None = Query(None, ge=1, le=400),
        attempt: int | None = Query(None, ge=1),
    ):
        return store.snapshot(find(run_id), episode, attempt)

    @app.get("/v1/runs/{run_id}/results")
    def results(run_id: str):
        root = find(run_id)
        return {
            "analysis": load(root / "analysis.json", {}),
            "workers": store.workers(root),
            "rows": store.compare_rows(root),
            "interaction": load(root / "interaction.json", {}),
        }

    @app.get("/v1/runs/{run_id}/artifacts")
    def artifacts(
        run_id: str,
        episode: int | None = Query(None, ge=1, le=400),
        attempt: int | None = Query(None, ge=1),
    ):
        return {"files": store.urls(find(run_id), episode, attempt)}

    @app.get("/v1/runs/{run_id}/files/{file:path}")
    def download(run_id: str, file: str, download: bool = False):
        path = store.safe_file(find(run_id), file)
        return FileResponse(path, filename=path.name if download else None)

    @app.get("/v1/runs/{run_id}/grid")
    def grid(run_id: str):
        spec = store.manifest(find(run_id))["spec"]
        if spec["mode"] != Mode.DEBUG:
            raise HTTPException(403, "仅真值调试可查看占据图")
        try:
            return Response(store.grid_image(spec["episode_ids"][0]), media_type="image/png")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/v1/runs/{run_id}/frame")
    def frame(
        run_id: str,
        episode: int,
        step: int | None = Query(None, ge=0, le=250000),
        attempt: int | None = None,
    ):
        root = find(run_id)
        path, _ = store.current(root, episode, attempt)
        if not path:
            raise HTTPException(404, "尚未收到画面")
        file = path / "latest.jpg" if step is None else path / "frames" / f"{step:08d}.jpg"
        if not file.is_file() or not file.resolve().is_relative_to(path.resolve()):
            raise HTTPException(404, "该帧未归档")
        return FileResponse(file, media_type="image/jpeg")

    @app.post("/v1/runs/{run_id}/abort", status_code=202)
    async def abort(run_id: str, request: Request, x_duplex_tab: Annotated[str, Header()]):
        manager.abort(find(run_id), controller(request.state.user, x_duplex_tab))
        return {"status": "abort_requested"}

    @app.post("/v1/runs/{run_id}/media")
    async def offer(run_id: str, request: Request, offer: Offer):
        root = find(run_id)
        if (
            store.manifest(root)["spec"]["mode"] == Mode.DEBUG
            or load(root / "status.json")["status"] != "running"
        ):
            raise HTTPException(409, "无实时视频")
        directory, _ = store.current(root, offer.number)
        if not directory or not (directory / "latest.jpg").is_file():
            raise HTTPException(409, "视频尚未就绪")
        token = request.cookies[COOKIE]
        return await media.answer(offer, root, directory, request.state.user, lambda: access.verify(token))

    async def authorize(ws, run_id):
        token = ws.cookies.get(COOKIE)
        user = access.verify(token)
        if not user or not same_origin(ws, required=True):
            await ws.close(4401)
            return None
        try:
            root = find(run_id)
        except HTTPException:
            await ws.close(4404)
            return None
        return root, user, lambda: access.verify(token)

    @app.websocket("/v1/runs/{run_id}/events")
    async def events(ws: WebSocket, run_id: str):
        if auth := await authorize(ws, run_id):
            await channel.events(ws, manager, *auth)

    @app.websocket("/v1/runs/{run_id}/frames")
    async def frames(ws: WebSocket, run_id: str, episode: int):
        if auth := await authorize(ws, run_id):
            root, _, verify = auth
            if episode not in store.manifest(root)["spec"]["episode_ids"] or root.parent.name == Mode.DEBUG:
                await ws.close(4403)
                return
            await channel.frames(ws, root, episode, verify)

    @app.websocket("/v1/runs/{run_id}/audio")
    async def audio(ws: WebSocket, run_id: str):
        if auth := await authorize(ws, run_id):
            from gateway.voice import serve_audio

            await serve_audio(ws, manager, *auth)

    web = static_root or runner.ROOT / "web/dist"
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True), name="web")
    return app
