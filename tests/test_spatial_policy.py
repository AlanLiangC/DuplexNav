"""Spatial navigation must keep the same stop and authority checks on all paths."""

from types import SimpleNamespace

import pytest

from brain.grounding import Grounding, Location
from contracts.messages import Command
from nav.geometry import Pose
from nav.lightnav import Prediction
from nav.spatial import SpatialSupervisor
from nav.trail import Corridor
from tests.test_geometry import view
from tests.test_observer import Replies


def setup(runtime):
    policy = SimpleNamespace(
        runtime=runtime, arc_limit=0.55, nav=SimpleNamespace(instruction="An oak bed.")
    )
    sup = SpatialSupervisor()
    ticket = runtime.ticket()
    sup.start(ticket)
    sup.trail.positions = [Pose()]
    sup.trail.free = Corridor(view())
    sup.check_outbound = True
    return sup, ticket, policy


@pytest.mark.parametrize("verdict", ["no", "unknown", "yes"])
def test_fallback_is_not_a_shortcut_around_outbound_verification(runtime, frame, verdict):
    sup, ticket, policy = setup(runtime)
    policy.vision = Replies("yes", "no", "unknown", verdict)
    sup.previous_frame = frame(0)
    pred = Prediction(True, ((0, 0, 0.01),), 1, 1, visible=True)
    action, _ = sup._fallback(policy, ticket, frame(20), pred)
    assert (action == "STOP") == (verdict == "yes")
    assert [f.step_id for f in policy.vision.calls[-1][1]] == [0, 20]
    assert sup._excluded() == (verdict == "no")
    assert policy.nav.instruction not in policy.vision.calls[-2][0]
    assert len(policy.vision.calls) == 4


def test_inspect_cropped_ground_target_uses_bounded_head_actions(runtime, frame, monkeypatch):
    sup, ticket, policy = setup(runtime)
    sup.steps = 3
    policy.vision = Replies()
    sup.target, sup.seen_at = (0.55, 0), 2
    sup.previous_confirmed = frame(10)
    sup.previous_evidence = Grounding(
        Location(status="match", point=(510, 955), opening=None, confidence=0.93, reason="地面可见地垫"),
        ("obs-10",),
        0.2,
        30,
    )
    missing = Grounding(
        Location(status="absent", point=None, opening=None, confidence=0.85, reason="图中未见地垫"),
        ("obs-20",),
        0.4,
        30,
    )
    monkeypatch.setattr("nav.spatial.locate", lambda *_: missing)
    pred = Prediction(True, ((0, 0, 0.01),), 1, 1)
    action, why = sup.decide(policy, ticket, frame(20), pred)
    assert why == "inspect_base" and action["parameters"]["angle_deg"] == -24
    sup.low_views = 2
    policy.vision = Replies("yes", "unknown", "yes")
    action, why = sup.decide(policy, ticket, frame(30), pred)
    assert (action, why) == ("STOP", "near_prior_view")
    assert len(policy.vision.calls) == 3


def test_identity_uses_matched_view_and_rechecks_authority(runtime, frame):
    sup, ticket, policy = setup(runtime)
    sup.previous_frame = frame(13)
    sup.support_frames = [frame(i) for i in (5, 10, 15)]
    policy.vision = Replies("unknown", "yes")
    assert sup._outbound_check(policy, ticket, frame(15)) is None
    assert [f.step_id for f in policy.vision.calls[-1][1]] == [5, 15]

    class Interrupted(Replies):
        def inspect(self, *args, **kwargs):
            runtime.command(Command(text="等一下"))
            return super().inspect(*args, **kwargs)

    policy.vision = Interrupted("yes")
    assert sup._outbound_check(policy, ticket, frame(20)) == (None, "expired")
    assert len(policy.vision.calls) == 1
