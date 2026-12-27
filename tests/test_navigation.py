import base64
import json
import math

import pytest
from xvi_navbench.contracts.public import public_command

from nav.lightnav import Frame, Navigator, ProtocolError
from nav.xvi_action import InvalidTrajectory, fit_prefix, head_pitch, turn


def test_fit_distance_and_wrap():
    result = fit_prefix([[0.1, 0, 0], [0.1, 0.2, 0], [0.6, 0.2, 0]], 0.55)
    assert result["parameters"]["points"][-1] == pytest.approx([0.35, 0.2, 0])
    public_command(result)
    result = fit_prefix([[0.10, 0, 0], [0.20, 0, 3.13], [0.1, 0, -3.13]], 0.25)
    assert abs(result["parameters"]["points"][-1][-1]) == pytest.approx(math.pi)


def test_reverse_and_direction_change():
    r = fit_prefix([[-0.03, 0, 0], [-0.3, 0, 0], [-0.25, 0, 0]])
    public_command(r)
    assert r["parameters"]["reverse"] is True
    assert len(r["parameters"]["points"]) == 2
    assert fit_prefix([[0.001, 0, 1]])["parameters"]["angle_deg"] == 55
    assert fit_prefix([[0, 0.1, -1]])["parameters"]["angle_deg"] in (-90, 90)
    assert head_pitch(-45)["parameters"]["angle_deg"] == -36
    assert head_pitch(55)["parameters"]["angle_deg"] == 25
    public_command(turn(-2.55))
    assert len(fit_prefix([[(i + 1) * 0.001, 0, 0] for i in range(500)])["parameters"]["points"]) == 256


@pytest.mark.parametrize("rows", [[], [[0, 0, 0]], [[float("nan"), 0, 0]], [[1, 2]], [["bad", 0, 0]]])
def test_never_implicit_stop(rows):
    with pytest.raises(InvalidTrajectory):
        fit_prefix(rows)


class Socket:
    def __init__(self):
        self.sent = []
        self.fail = False
        self.bad_seq = False
        self.rc = 0

    def send(self, wire):
        self.sent.append(json.loads(wire))

    def recv(self, **kwargs):
        if self.fail:
            self.fail = False
            raise ConnectionError
        request = self.sent[-1]
        return json.dumps(
            {
                "action": request["action"],
                "data": {
                    "rc": self.rc,
                    "task": "vlnce",
                    "waypoint_dt_s": 0.1,
                    "seq": request["data"].get("seq", 0) + int(self.bad_seq),
                    "stop": False,
                    "actions": {"actions": [[0.3, 0, 0]]},
                },
            }
        )

    def close(self):
        pass


def test_whitelist_and_reconnect(frame):
    sock = Socket()
    nav = Navigator(connect_fn=lambda *a, **kw: sock)
    nav.reset("random-session", "walk ahead")
    obs = dict(
        step_id=0,
        observation_id="0",
        rgb_b64=base64.b64encode(frame(0).jpeg),
        secret="EXPERT_PATH",
        head={"pitch_deg": 12, "target": "EXPERT_PATH"},
        odometry={"forbidden": "EXPERT_PATH"},
    )
    first = Frame.decode(obs, lambda o: base64.b64decode(o["rgb_b64"]))
    assert nav.predict(first).points == ((0.3, 0, 0),)
    assert not nav.buffer(frame(2))
    assert nav.buffer(frame(5))
    sock.fail = True
    nav.predict(frame(10))
    assert nav.reconnects == 1
    assert "EXPERT_PATH" not in json.dumps(sock.sent)
    assert [r["data"]["instruction"] for r in sock.sent[-3:]] == ["", "", "walk ahead"]
    with pytest.raises(ProtocolError):
        nav.predict(frame(10))
    sock.bad_seq = True
    with pytest.raises(ProtocolError):
        nav.predict(frame(20))
    sock.rc = 400
    with pytest.raises(ProtocolError):
        nav.reset("other", "return")


def test_one_decision_must_not_be_sent_twice(frame):
    sock = Socket()
    nav = Navigator(connect_fn=lambda *a, **kw: sock)
    nav.reset("a", "go")
    nav.predict(frame(0))
    with pytest.raises(ProtocolError):
        nav.predict(frame(0))
    nav.reset("b", "come back")
    nav.predict(frame(0))
    assert len(nav.history) == 1
