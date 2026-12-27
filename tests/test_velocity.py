from types import SimpleNamespace

import pytest

from adapters.go2.velocity import Limits, Velocity, VelocityGate, ros2_sink


def test_gate_expires_independently_and_needs_rearm():
    now = 0.0
    commands = []
    gate = VelocityGate(commands.append, Limits(0.2, 0.3, 0.5), clock=lambda: now)
    first = gate.arm()
    now = 0.2
    assert gate.offer(first, Velocity(0.1, 0.1), 0.18)
    assert gate.tick() and commands[-1] == Velocity(0.1, 0.1)
    assert not gate.offer(first, Velocity(0.2, 0), 0.17)
    now = 0.70
    assert not gate.tick() and commands[-1] == Velocity()
    assert not gate.offer(first, Velocity(0.1, 0), 0.7)
    second = gate.arm()
    now = 0.78
    assert not gate.offer(first, Velocity(0.1, 0), 0.75)
    assert gate.offer(second, Velocity(0.1, 0), 0.75)
    gate.disarm()
    assert not gate.tick() and commands[-1] == Velocity()


@pytest.mark.parametrize(
    "value", [Velocity(-0.1, 0), Velocity(0.3, 0), Velocity(float("nan"), 0), Velocity(0, -2.0)]
)
def test_invalid_reference_revokes_lease(value):
    now = 0.0
    out = []
    gate = VelocityGate(out.append, Limits(0.2, 0.3, 0.5), clock=lambda: now)
    token = gate.arm()
    now = 0.1
    assert not gate.offer(token, value, now)
    assert not gate.tick() and out == [Velocity(), Velocity()]


def test_ros_sink_is_explicit_and_not_an_sdk_action_bridge():
    out = []

    def new():
        return SimpleNamespace(linear=SimpleNamespace(), angular=SimpleNamespace())

    pub = ros2_sink(SimpleNamespace(publish=out.append), new)
    pub(Velocity(0.12, -0.21))
    assert out[-1].linear.x == 0.12 and out[-1].angular.z == -0.21
    gate = VelocityGate(pub, Limits(0.2, 0.3, 0.5))
    with pytest.raises(TypeError):
        gate.offer(gate.arm(), {"kind": "path"}, 0)
    assert not gate.tick()
    assert out[-1].linear.x == out[-1].angular.z == 0.0
