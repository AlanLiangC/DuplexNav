"""Loopback test of the real collector transport, navigation and stop/resume path."""

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

import httpx
import websockets
from websockets.sync.client import connect

from adapters.go2.agent import open_link, stream
from adapters.go2.sensors import Replay
from gateway.access import COOKIE
from gateway.local_client import verify_instance

PORT = int(os.environ.get("DUPLEX_PORT", "7861"))
ORIGIN = f"http://127.0.0.1:{PORT}"
TAB = uuid.uuid4().hex


async def exercise(api):
    async def command(op, state=None, text=""):
        data = dict(op=op, text=text)
        if state:
            data.update(device=state["id"], revision=state["revision"])
        result = await api.post("go2/action", json=data)
        result.raise_for_status()
        return result.json()

    code = (await command("pair"))["code"]
    replay = Replay(
        Path(
            os.environ.get(
                "GO2_FRAMES",
                str(
                    Path(os.environ["DUPLEX_RUNS"])
                    / "home10_eval/h10-duplex-055-s42/episodes/0288/attempts/0001/frames"
                ),
            )
        )
    )

    def sender():
        with open_link(PORT, code) as link:
            hello = dict(protocol="go2.v1", mode="replay", camera="pinhole", interface="replay")
            try:
                stream(replay, link, hello, limit=125)
            except websockets.exceptions.ConnectionClosedOK:
                pass

    options = {"proxy": None} if int(websockets.__version__.split(".")[0]) >= 15 else {}
    with connect(
        f"ws://127.0.0.1:{PORT}/v1/go2/watch",
        origin=ORIGIN,
        additional_headers={"Cookie": f"{COOKIE}={api.cookies[COOKIE]}"},
        **options,
    ) as watch:
        task = asyncio.create_task(asyncio.to_thread(sender))
        last = ""
        s = None

        async def until(condition, *, visible=True):
            nonlocal last
            for _ in range(95):
                if task.done():
                    task.result()
                    raise RuntimeError("early disconnect")
                watch.send(json.dumps(dict(tab=TAB, last=last, visible=visible)))
                state = json.loads(await asyncio.to_thread(watch.recv, timeout=3))
                last = state["key"]
                if condition(state):
                    return state
                await asyncio.sleep(0.045)
            raise TimeoutError(state["events"][:2])

        try:
            s = await until(lambda s: s["image"])
            await command("start", s, "Walk forward along the corridor and stop at the far end.")
            s = await until(lambda s: s["telemetry"]["receipt"] == "preview")
            pred = s["policy"]["prediction"]
            assert len(pred["points"]) == 10 and not pred["stop"]
            print(
                "LightNav", pred["ms"], "ms · source", pred["source"], "· edge ack", s["telemetry"]["ack"]
            )
            s = await until(lambda s: s["policy"]["state"] == "HELD", visible=False)
            assert s["policy"]["prediction"] is None
            await command("resume", s)
            s = await until(lambda s: s["policy"]["prediction"])
            assert s["policy"]["prediction"]["source"] > pred["source"]
            await command("end", s)
            s = await until(lambda s: s["policy"] is None)
            await command("disconnect", s)
            await asyncio.wait_for(task, timeout=4)
            print(
                "PASS · websockets",
                websockets.__version__,
                "· camera replay → gateway → LightNav → preview → hide → hold → resume → end",
            )
        finally:
            if not task.done() and s:
                await command("disconnect", s)


async def main():
    async with httpx.AsyncClient(
        base_url=ORIGIN + "/v1/",
        trust_env=False,
        timeout=10,
        headers={"X-Duplex-Client": "cli", "X-Duplex-Tab": TAB},
    ) as api:
        key = await verify_instance(api, Path(os.environ["DUPLEX_LOCAL"]))
        (await api.post("login", json={"key": key})).raise_for_status()
        try:
            response = await api.get("go2")
            if response.status_code == 404:
                raise SystemExit("当前网关未加载 Go2。确认没有进行中的任务后，重启 console。")
            state = response.raise_for_status().json()
            print(
                state["protocol"],
                "· GPU",
                state.get("commit", "unknown"),
                "·",
                state["device"]["mode"] if state["device"] else "standby",
            )
            if state["device"] and state["device"]["mode"] != "replay":
                print("Orin ·", state["device"].get("commit", "unknown"))
            if sys.argv[1] == "smoke":
                if state["device"]:
                    raise SystemExit("occupied gateway")
                await exercise(api)
        finally:
            await api.post("logout")


if __name__ == "__main__":
    asyncio.run(main())
