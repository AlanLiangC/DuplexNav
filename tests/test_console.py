"""API and on-disk integration checks. No model or GPU is impersonated."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from contracts.messages import RunSpec
from evaluation import runner
from gateway.access import Lease
from gateway.app import create_app
from gateway.store import read_since, resume_offset
from memory.journal import save

ORIGIN = {"origin": "http://testserver"}
OWNER = "browser-a-12345"
OTHER = "browser-b-12345"
KEY = "tests-1234567890123456789012345"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RUNS", tmp_path / "runs")
    monkeypatch.setenv("DUPLEX_RUNS", str(runner.RUNS))
    return create_app(key=KEY, static_root=tmp_path / "no-frontend")


def login(c):
    assert c.post("/v1/login", headers=ORIGIN, json={"key": KEY}).is_success


def test_auth_and_catalog(app):
    with TestClient(app) as c:
        assert c.get("/v1/runs").status_code == 401
        assert (
            c.post("/v1/login", headers={"origin": "https://denied.invalid"}, json={"key": KEY}).status_code
            == 403
        )
        assert c.post("/v1/login", headers=ORIGIN, json={"key": "bad"}).status_code == 401
        login(c)
        rows = c.get("/v1/episodes").json()["episodes"]
        assert len(rows) == 400 and all("goal" not in e and "start" not in e for e in rows)
        assert c.get("/v1/episodes/341/preview").headers["content-type"].startswith("image/")
        assert len(c.get("/v1/episodes?family=abstract").json()["episodes"]) == 5
        assert c.get("/v1/episodes/401/preview").status_code == 404
        assert c.post("/v1/logout", headers=ORIGIN).is_success
        assert c.get("/v1/runs").status_code == 401


def test_unavailable_cannot_start_eval(app, monkeypatch):
    async def disconnected(**kwargs):
        return {"services": {"gpu": True, "sdk": True, "nav": False, "vision": True}}

    monkeypatch.setattr(app.state.manager.health, "check", disconnected)
    with TestClient(app) as c:
        login(c)
        spec = {"mode": "home10_eval", "episode_ids": [1], "policy_profile": "lightnav"}
        r = c.post("/v1/runs", headers={**ORIGIN, "x-duplex-tab": OWNER}, json=spec)
        assert r.status_code == 503 and "nav" in r.json()["detail"]
        assert not c.get("/v1/runs").json()["runs"]


def test_abotn_visibility_and_media(app, monkeypatch):
    async def disconnected(**kwargs):
        return {"services": {"nav": False}}

    monkeypatch.setattr(app.state.manager.health, "check", disconnected)
    headers = {**ORIGIN, "x-duplex-tab": OWNER}
    url = "/v1/abotn/runs"
    detail = url + "/trial"
    file = detail + "/poi/1/"
    with TestClient(app) as c:
        assert c.get(url).status_code == 401
        assert c.get("/v1/abotn/catalog").status_code == 401
        login(c)
        assert c.get(url).json() == []
        assert c.post(url, headers=headers, json=dict(split="poi", index=0)).status_code == 422
        assert c.post(url, headers=headers, json=dict(split="other", index=1)).status_code == 422
        spec = dict(split="poi", index=1)
        assert c.post(url, headers=headers, json=spec).status_code == 503
        root = runner.RUNS / "abotn/trial"
        folder = root / "poi/scene/traj_1"
        folder.mkdir(parents=True)
        save(
            root / "manifest.json",
            dict(created="2026", selection=[dict(**spec, scene="scene", task="traj_1")]),
        )
        save(root / "status.json", dict(status="running"))
        save(folder / "result.json", dict(success=True))
        assert c.get(url).json()[0]["id"] == "trial"
        assert c.get("/v1/runs").json()["runs"] == []
        assert c.post(url, headers=headers, json=spec).status_code == 409
        assert c.get(detail).status_code == 409
        assert c.get(file + "result.json").status_code == 409
        save(root / "status.json", dict(status="completed"))
        save(root / "analysis.json", dict(scored=1))
        (root / "results.csv").write_text("split,index,success\npoi,1,1\n")
        (folder / "playback.mp4").symlink_to(root / "manifest.json")
        assert c.get(detail).json()["rows"][0]["success"] == "1"
        assert c.get(file + "result.json").json()["success"]
        assert c.get(file + "playback.mp4").status_code == 404
        assert c.get(file + "episode.sqlite").status_code == 404
        assert c.get(detail + "/poi/2/result.json").status_code == 404


def receive_until(ws, check):
    for _ in range(40):
        m = ws.receive_json()
        if check(m):
            return m
    raise AssertionError("missing event")


def test_debug_live_two_tabs_and_reconnect(app):
    with TestClient(app) as c:
        login(c)
        spec = dict(
            request_id="debug-create-1", mode="oracle_debug", episode_ids=[341], policy_profile="grid"
        )
        headers = {**ORIGIN, "x-duplex-tab": OWNER}
        r = c.post("/v1/runs", headers=headers, json=spec)
        assert r.status_code == 202, r.text
        key = r.json()["run_id"]
        url = "/v1/runs/" + key
        assert key == c.post("/v1/runs", headers=headers, json=spec).json()["run_id"]
        assert c.post("/v1/runs", headers=headers, json={**spec, "episode_ids": [1]}).status_code == 409
        with c.websocket_connect(url + "/events", headers=ORIGIN) as ws:
            ws.send_json(dict(type="hello", tab=OWNER))

            def live(m):
                return m["type"] == "snapshot" and m["data"]["state"]

            assert receive_until(ws, live)["control"]
            assert c.get(url + "/grid").headers["content-type"] == "image/png"
            hold = dict(type="command", command=dict(kind="hold", event_id="hold-a"))
            ws.send_json(hold)
            receive_until(ws, lambda m: m["type"] == "queued")
            seen = receive_until(ws, lambda m: live(m) and m["data"]["state"]["state"] == "HELD")
            seq = seen["data"]["state"]["seq"]
            ws.send_json(hold)
            assert (
                receive_until(ws, lambda m: m["type"] == "receipt")["event"]["payload"]["event_id"]
                == "hold-a"
            )
            with c.websocket_connect(url + "/events", headers=ORIGIN) as w2:
                w2.send_json(dict(type="hello", tab=OTHER))
                assert not receive_until(w2, live)["control"]
                w2.send_json(dict(type="command", command=dict(kind="end")))
                assert receive_until(w2, lambda m: m["type"] == "error")["status"] == 403
        with c.websocket_connect(url + "/events", headers=ORIGIN) as ws:
            ws.send_json(dict(type="hello", tab=OWNER, last_event_seq=seq, attempt=1))
            assert receive_until(ws, live)["control"]
            ws.send_json(dict(type="command", command=dict(kind="resume")))
            assert receive_until(ws, lambda m: m["type"] == "events")["events"][0]["seq"] > seq
            ws.send_json(dict(type="command", command=dict(kind="end")))
            receive_until(ws, lambda m: m["type"] == "done")
        assert c.get(url).json()["run"]["status"] == "ended"
        assert c.get(url + "/files/manifest.json").is_success
        assert c.get(url + "/files/source/evaluation/runner.py").status_code == 404
        assert c.get(url + "/files/episodes/0341/attempts/0001/route.json").is_success
        assert c.get(url + "/files/episodes/0341/attempts/0001/episode.sqlite").status_code == 404
        assert c.get(url + "/files/%2e%2e%2fconsole.key").status_code == 404


def test_no_control_and_oracle_files_during_benchmark(app):
    root = runner.create_run(RunSpec(mode="home10_eval", policy_profile="lightnav", episode_ids=[235]))
    (root / "report.html").symlink_to(root.parent.parent.parent / "outside")
    with TestClient(app) as c:
        login(c)
        url = "/v1/runs/" + root.name
        assert c.get(url + "/grid").status_code == 403
        assert c.get(url + "/files/report.html").status_code == 404
        assert c.get(url + "?episode=1").status_code == 404
        with c.websocket_connect(url + "/events", headers=ORIGIN) as ws:
            ws.send_json(dict(type="hello", tab=OWNER))
            ws.send_json({"type": "command", "command": {"kind": "end"}})
            assert receive_until(ws, lambda m: m["type"] == "error")["status"] == 403
        assert not list(root.rglob("commands.jsonl"))


def test_half_written_event_and_expired_control(tmp_path):
    p = tmp_path / "events.jsonl"
    p.write_bytes(b'{"seq":1}\n{"se')
    off, rows = read_since(p, 0, 0)
    assert len(rows) == 1
    assert resume_offset(p, 1) == off
    assert resume_offset(p, 2) is None
    with p.open("ab") as f:
        f.write(b'q":2}\n')
    _, rows = read_since(p, off, 1)
    assert rows == [{"seq": 2}]
    assert resume_offset(p, 2) == p.stat().st_size
    lease = Lease()
    lease.claim(("a", OWNER), takeover=True)
    assert not lease.claim(("a", OTHER), takeover=True)
    lease.deadline = time.monotonic() - 0.1
    lease.expire(interactive=True)
    assert lease.needs_hold
    assert lease.claim(("b", OTHER), takeover=True)


def test_live_journal_can_lead_coalesced_state(app, monkeypatch):
    from gateway import channel
    from memory.journal import save

    root = runner.create_run(RunSpec(mode="home10_eval", policy_profile="lightnav", episode_ids=[1]))
    attempt = runner.start_attempt(root, 1)
    save(attempt / "state.json", {"seq": 1})
    (attempt / "events.jsonl").write_bytes(b'{"seq":1}\n{"seq":2}\n')
    real_snapshot = channel.snapshot
    iterations = 0

    def snapshots(*args):
        nonlocal iterations
        iterations += 1
        snap = real_snapshot(*args)
        snap["run"]["status"] = "running" if iterations % 2 else "completed"
        return snap

    monkeypatch.setattr(channel, "snapshot", snapshots)
    with TestClient(app) as c:
        login(c)
        for seq in (1, 2, 7):
            with c.websocket_connect(f"/v1/runs/{root.name}/events", headers=ORIGIN) as ws:
                ws.send_json(dict(type="hello", tab=OWNER, last_event_seq=seq, attempt=1))
                messages = []
                while (msg := ws.receive_json())["type"] != "done":
                    messages.append(msg)
                assert sum(m["type"] == "reset" for m in messages) == int(seq == 7)
                assert [e["seq"] for m in messages for e in m.get("events", [])] == (
                    [1, 2] if seq == 7 else [k for k in (1, 2) if k > seq]
                )


def test_exporter_cannot_publish_scoring_sidecars_before_summary(app):
    from gateway.store import urls
    from memory.journal import save

    root = runner.create_run(RunSpec(mode="home10_eval", policy_profile="lightnav", episode_ids=[235]))
    attempt = runner.start_attempt(root, 235)
    names = ["metrics.json", "trajectory.csv", "map.png", "playback.mp4"]
    for name in names:
        (attempt / name).write_bytes(b"staged")
    with TestClient(app) as c:
        login(c)
        url = f"/v1/runs/{root.name}/files/{attempt.relative_to(root)}/"
        assert not set(names).intersection(r["name"] for r in urls(root))
        for name in names:
            assert c.get(url + name).status_code == 404
        save(attempt / "summary.json", {"status": "completed"})
        for name in names:
            assert c.get(url + name).status_code == 200


def test_draft_preview_is_authenticated_side_effect_free_and_typed(app, tmp_path):
    with TestClient(app) as c:
        url = "/v1/turns/preview"
        payload = {"kind": "text", "text": "先去卧室，哎不对，改到窗边。", "event_id": "draft1"}
        assert c.post(url, headers=ORIGIN, json=payload).status_code == 401
        login(c)
        preview = c.post(url, headers=ORIGIN, json=payload)
        assert preview.status_code == 200
        item = preview.json()
        assert item["intent"] == "replace"
        assert item["command"]["event_id"] == "draft1"
        assert item["stages"] == ["窗边"]
        assert item["command"]["text"] == "窗边"
        assert item["command"]["kind"] == "replace"
        assert c.post(url, headers=ORIGIN, json={"text": "结束本局"}).json()["command"] is None
        assert c.post(url, headers=ORIGIN, json={"text": "等一下"}).json()["command"]["kind"] == "hold"
        assert c.post(url, headers=ORIGIN, json={"kind": "point", "point": [12, 3]}).status_code == 422
        assert c.post(url + "?policy_profile=grid", headers=ORIGIN, json=payload).status_code == 422
        assert c.get("/v1/runs").json()["runs"] == []
        evaluation = {
            "mode": "home10_eval",
            "policy_profile": "duplex",
            "episode_ids": [288],
            "opening": item["command"],
        }
        assert (
            c.post("/v1/runs", headers={**ORIGIN, "X-Duplex-Tab": OWNER}, json=evaluation).status_code
            == 422
        )
        assert c.get("/v1/runs").json()["runs"] == []
