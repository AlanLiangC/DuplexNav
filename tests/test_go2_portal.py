"""Mac portal tests with a private HTTP server and in-memory stand-ins, no hardware."""

import http.client
import json
import threading
from types import SimpleNamespace

import pytest

from adapters.go2.sensors import check_avoidance
from deploy.go2.portal import bridge, server


@pytest.mark.parametrize(
    "value", ["-oProxyCommand=x", "ssh://-i", "u@host;id", "a\nb", "a:0", "a:65536", None]
)
def test_reject_invalid_hosts(value):
    with pytest.raises(bridge.Problem):
        bridge.endpoint(value)


def test_preserve_ssh_hosts_and_reject_multiline_secrets():
    assert bridge.endpoint("root@localhost:2223") == "ssh://root@localhost:2223"
    assert bridge.endpoint("go2-orin") == "go2-orin"
    with pytest.raises(bridge.Problem):
        bridge.validate(dict(gpu="gpu", robot="go2", robotPassword="a\nb"))


@pytest.mark.parametrize(
    "reuse,mode,wrong_browser",
    [(True, "auto", False), (False, "auto", False), (True, "existing", True), (True, "existing", False)],
)
def test_portal_routes_and_verification(monkeypatch, reuse, mode, wrong_browser):
    routes, reads, closed = {}, [], []
    port = 54321 if reuse else 7861
    monkeypatch.setattr(bridge, "port_in_use", lambda: reuse)
    monkeypatch.setattr(bridge, "private_port", lambda: 54321)

    def tunnel(host, password, forward, command, label):
        routes[host] = forward
        return SimpleNamespace(login=("proof", "s" * 32), close=lambda: closed.append(host))

    def request(path, *, port, challenge="", cookie="", pair=False):
        reads.append((port, path, bool(challenge), pair))
        if challenge:
            return "other" if wrong_browser and port == 7861 else "proof"
        if pair:
            # End the test before any pairing code can be sent.
            raise bridge.Problem("fixture finished")
        return {"services": {"nav": True}, "device": None}

    monkeypatch.setattr(bridge, "Tunnel", tunnel)
    monkeypatch.setattr(bridge, "gateway", request)
    session = bridge.Session(dict(gpu="gpu", robot="robot", forward=mode))
    assert session.finished.wait(2)
    assert routes["gpu"] == ["-L", f"127.0.0.1:{port}:127.0.0.1:7861"]
    if wrong_browser:
        assert closed == ["gpu"] and "robot" not in routes
        assert all(read[2] for read in reads)
        assert "未指向所选 GPU" in session.snapshot()["message"]
        return
    assert closed == ["robot", "gpu"]
    assert routes["robot"] == ["-R", f"127.0.0.1:17861:127.0.0.1:{port}"]
    assert session.browser_port == (7861 if mode == "existing" else port)
    assert {p for p, _, verify, _ in reads if verify} == {port, session.browser_port}
    assert all(p == port for p, _, verify, _ in reads if not verify)
    assert reads[-1] == (port, "go2/action", False, True)
    assert session.snapshot()["message"] == "fixture finished"


@pytest.mark.parametrize("code", ["link", "expired"])
def test_detached_device_keeps_trip_reason(code):
    state = dict(id="", events=[{"text": "Orin 保护锁定 · " + code}])
    with pytest.raises(bridge.Problem, match=bridge.REASONS[code]):
        bridge.assess(state, "abc", "on")


def test_only_fresh_live_device_can_enter():
    sample = dict(id="abc", device=dict(mode="live"), telemetry=dict(block=""), seq=100, age=140)
    assert bridge.assess(sample, "abc", "on")["phase"] == "ready"
    stopped = dict(sample, telemetry=dict(block="trajectory", trip="轨迹 #41 · 目标点位于机身后方"))
    info = bridge.assess(stopped, "abc", "on")
    assert info["phase"] == "ready" and info["block"] == "trajectory" and "#41" in info["message"]
    locked = dict(sample, telemetry=dict(block="avoidance"))
    for switch in ("off", "unavailable"):
        info = bridge.assess(locked, "abc", switch)
        assert info["phase"] == "ready" and info["block"] == "avoidance"
    for s in (dict(sample, age=750), dict(sample, telemetry=None), dict(sample, seq=0)):
        assert bridge.assess(s, "abc", "on")["phase"] == "waiting"
        assert bridge.assess(s, "abc", "off")["phase"] == "waiting"
    for s in (
        dict(sample, id="changed"),
        dict(sample, device=dict(mode="shadow")),
        dict(sample, telemetry=dict(trip="sdk")),
    ):
        with pytest.raises(bridge.Problem):
            bridge.assess(s, "abc", "on")


class Switch:
    def __init__(self):
        self.on = False
        self.writes = []

    def SwitchGet(self):
        return 0, self.on

    def SwitchSet(self, on):
        self.writes.append(on)
        self.on = on
        return 0


def test_avoidance_requires_deliberate_stationary_request_and_positive_readback():
    class Idle:
        lock = threading.RLock()
        active = armed = trip = ack = False
        state = dict(t=10.0, speed=[0, 0, 0])
        clock = staticmethod(lambda: 10.1)

    ctrl = Idle()
    client = Switch()
    assert check_avoidance(ctrl, client) == "off"
    for key in ("active", "armed", "trip", "ack"):
        setattr(ctrl, key, True)
        assert check_avoidance(ctrl, client, enable=True) == "off"
        setattr(ctrl, key, False)
    ctrl.state["speed"][0] = 0.2
    assert check_avoidance(ctrl, client, enable=True) == "off"
    assert client.writes == []
    ctrl.state["speed"][0] = 0.0
    assert check_avoidance(ctrl, client, enable=True) == "on"
    assert client.writes == [True] and ctrl.avoidance == (True, 10.1)
    client.SwitchGet = lambda: (1, True)
    assert check_avoidance(ctrl, client) == "unavailable"
    assert ctrl.avoidance[0] is None


def test_local_auth_and_navigation_handoff(monkeypatch):
    monkeypatch.setattr(server, "PORT", 0)
    with server.Portal() as portal:
        port = portal.server_address[1]
        host = f"127.0.0.1:{port}"
        monkeypatch.setattr(server, "HOST", host)
        monkeypatch.setattr(server, "ORIGIN", "http://" + host)
        thread = threading.Thread(target=portal.serve_forever, daemon=True)
        thread.start()

        def post(op, payload=None, cookie="", origin=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request(
                    "POST",
                    "/portal-api/" + op,
                    json.dumps(payload or {}),
                    {
                        "X-Duplex-Portal": "1",
                        "Content-Type": "application/json",
                        "Origin": origin or server.ORIGIN,
                        "Cookie": cookie,
                    },
                )
                r = conn.getresponse()
                return r.status, json.loads(r.read()), r.getheader("Set-Cookie", "")
            finally:
                conn.close()

        try:
            assert post("state")[0] == 401
            assert post("unlock", dict(key=portal.key), origin="https://other.invalid")[0] == 403
            status, _, token = post("unlock", dict(key=portal.key))
            assert status == 200 and "HttpOnly" in token
            cookie = token.split(";")[0]
            assert post("enter", cookie=cookie)[0] == 409
            assert post("start", cookie=cookie)[0] == 409
            assert post("enable", cookie=cookie)[0] == 409
            fake = object.__new__(bridge.Session)
            fake.lock = threading.Lock()
            fake.verify = lambda: None
            fake.hosts = {}
            fake.info = {}
            fake.cancel = threading.Event()
            fake.enable = threading.Event()
            fake.cookie = "test-session"
            portal.session = fake
            fake.device_id = "pair1"
            sample = dict(
                id="pair1", device=dict(mode="live"), telemetry=dict(block="avoidance"), seq=3, age=100
            )
            monkeypatch.setattr(bridge, "gateway", lambda *a, **kw: sample)
            fake.update(phase="ready", avoidance="off", block="avoidance")
            status, result, session = post("enter", cookie=cookie)
            assert status == 200 and result == {"url": "http://127.0.0.1:7861/#page=go2"}
            assert session.startswith("duplex_session=test-session;") and "HttpOnly" in session
            assert fake.snapshot()["block"] == "avoidance" and not fake.enable.is_set()
            sample["age"] = 800
            assert post("enter", cookie=cookie)[0] == 409
            sample["age"] = 10
            assert post("enable", {"confirm": True}, cookie)[0] == 409
            assert post("enable-avoidance", cookie=cookie)[0] == 409 and not fake.enable.is_set()
            assert post("enable-avoidance", {"confirm": True}, cookie)[0] == 200 and fake.enable.is_set()
            fake.update(phase="ready", avoidance="on", block="")
            sample["telemetry"]["block"] = ""
            assert post("enter", cookie=cookie)[0] == 200
            fake.edge_port = 51111
            fake.challenge = "test"
            fake.proof = "verified"
            del fake.verify

            def stale_ide(path, *, port, **kwargs):
                if port == 7861:
                    assert path == "health" and "cookie" not in kwargs
                    raise TimeoutError()
                assert port == fake.edge_port
                return fake.proof if path == "health" else sample

            monkeypatch.setattr(bridge, "gateway", stale_ide)
            assert post("enter", cookie=cookie)[0] == 400
            fake.browser_port = fake.edge_port
            status, reply, _ = post("enter", cookie=cookie)
            assert status == 200 and reply["url"] == "http://127.0.0.1:51111/#page=go2"
        finally:
            portal.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize(
    "busy,block,retry", [(False, "avoidance_off", True), (True, "", False), (False, "", False)]
)
def test_only_locked_idle_poll_retries_once(monkeypatch, busy, block, retry):
    session = object.__new__(bridge.Session)
    session.lock = threading.Lock()
    session.enable = threading.Event()
    session.enable.set()
    session.cancel = threading.Event()
    session.hosts = {}
    session.info = {}
    session.cookie = "test"
    session.update(phase="ready", busy=busy, block=block)
    calls = []

    def read(path, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise TimeoutError()
        return dict(id="robot", device=dict(mode="live"), telemetry=dict(block=block), age=100, seq=2)

    session.verify = lambda: calls.append("verify")
    monkeypatch.setattr(bridge, "gateway", read)
    robot = SimpleNamespace(paired="robot", avoidance="off", error=None)
    if retry:
        result = session.poll_device(robot, False)
        assert result["block"] == block and calls == ["go2", "verify", "go2"]
    else:
        with pytest.raises(bridge.Problem):
            session.poll_device(robot, False)
        assert calls == ["go2"]
    assert not session.enable.is_set()
