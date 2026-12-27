"""Only a current, locally re-observed object can complete a report visit."""

import math
from types import SimpleNamespace

import pytest

from adapters.xvi.duplex_policy import DuplexPolicy
from contracts.messages import Command
from nav.geometry import Estimate, Pose
from nav.revisit import NEAR_M, Revisit, correction, range_check
from nav.xvi_action import fit_prefix
from tests.test_observer import Replies
from tests.test_reference import observe


class StubDepth:
    def __init__(self):
        self.seen = []
        self.closed = False

    def estimate(self, f):
        self.seen.append(f.step_id)
        return f

    def close(self):
        self.closed = True


def proposal(runtime, frame, *answers):
    r = runtime
    watch = observe(r, frame)
    ref = r.boundary
    r.command(Command(text="过去看看"))
    r.observe(frame(180, (44, 188, 55)), decision=True)
    session = Revisit(r.ticket(), watch.id, ref)
    policy = SimpleNamespace(runtime=r, vision=Replies(*answers), arc_limit=0.55)
    policy._reference_stop = lambda *args: DuplexPolicy._reference_stop(policy, *args)
    return session, policy


def test_a_report_cannot_verify_itself(runtime, frame):
    r = runtime
    observe(r, frame)
    r.command(Command(text="过去看看"))
    policy = SimpleNamespace(runtime=r, vision=Replies("yes"))
    assert DuplexPolicy._reference_stop(policy, r.ticket(), r.boundary, "model") == "reference_unconfirmed"
    assert not policy.vision.calls
    visit = r.active
    assert not r.commit(r.ticket(), "STOP", pytest.fail, evidence="model")
    assert visit.state == "cancelled" and visit.review == "unconfirmed"


@pytest.mark.parametrize(
    ("delta", "method", "status", "inliers", "walk", "expect"),
    [
        (Pose(0.51, 0.03, 0.02), "bidirectional", "completed", 42, 0.55, True),
        (Pose(0.51), "paired_flow", "completed", 40, 0.55, True),
        (Pose(0.50), "prior", "completed", 40, 0.55, False),
        (Pose(0.50), "rgb_pnp", "completed", 40, 0.55, False),
        (Pose(0.50), "bidirectional", "failed", 40, 0.55, False),
        (Pose(0.50), "bidirectional", "completed", 12, 0.55, False),
        (Pose(0.18), "bidirectional", "completed", 40, 0.55, False),
        (Pose(0.38, 0.19), "bidirectional", "completed", 40, 0.55, False),
        (Pose(0.88), "bidirectional", "completed", 40, 0.55, False),
        (Pose(0.5), "bidirectional", "completed", 40, -0.55, False),
        (Pose(0.5, yaw=1), "bidirectional", "completed", 40, 0.55, False),
    ],
)
def test_correction_requires_two_way_registration(
    monkeypatch, frame, delta, method, status, inliers, walk, expect
):
    src, dst = frame(110), frame(245)
    dep = StubDepth()
    match = Estimate(delta, 63, inliers, spread=65, error_px=1.1, method=method)
    monkeypatch.setattr("nav.revisit.register_pair", lambda a, b: match)
    leg = (src, dst, fit_prefix([(walk, 0, 0)]), status)
    action, info = correction(leg, frame(90), dst, 0.25, lambda: dep)
    assert bool(action) == expect
    if action:
        assert dep.seen == [110, 245] and dep.closed
        assert info["inliers"] == inliers
        assert action["parameters"]["reverse"]
        assert math.hypot(*action["parameters"]["points"][-1][:2]) <= 0.250001


def test_absent_depth_is_a_skipped_correction(frame):
    class Offline(StubDepth):
        def estimate(self, frame):
            raise OSError

    depth = Offline()
    leg = (frame(110), frame(200), fit_prefix([(0.5, 0, 0)]), "completed")
    action, info = correction(leg, frame(85), frame(200), 0.55, lambda: depth)
    assert not action and info["error"] == "OSError" and depth.closed


@pytest.mark.parametrize("sign", [-1, 1])
def test_turn_to_supported_side_then_compare_new_frame(runtime, frame, sign, monkeypatch):
    r = runtime
    initial = r.active
    plan, policy = proposal(r, frame, "no", "yes")
    plan._locate = lambda *args: (550, 500)
    monkeypatch.setattr("nav.revisit.range_check", lambda *args: {"distance_m": 0.86, "near": True})
    visit = r.active
    plan.bearing = math.radians(32 * sign)
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_turn" and action["parameters"]["angle_deg"] * sign > 0
    assert plan.turns == 0  # A suggestion is not an execution.
    issued = []
    assert r.commit(r.ticket(), action, issued.append, evidence=cause)
    plan.committed(action, cause)
    r.observe(frame(340), decision=True, feedback="completed")
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_matched" and action == "STOP"
    assert not r.commit(r.ticket(), action, issued.append, evidence=cause)
    assert len(issued) == 1 and r.active == initial
    assert visit.evidence == ["obs-340"] and visit.review == "matched"
    assert visit.review_anchor == "obs-340" and visit.review_distance_m == 0.86


def test_bounded_without_visual_match(runtime, frame):
    r = runtime
    initial = r.active
    plan, policy = proposal(r, frame, "no", "unknown", "no")
    plan.bearing = math.radians(34)
    for i in (280, 380):
        action, cause = plan.next(policy, r.ticket(), r.boundary)
        assert cause == "reference_turn"
        assert r.commit(r.ticket(), action, lambda a: {}, evidence=cause)
        plan.committed(action, cause)
        r.observe(frame(i), decision=True, feedback="completed")
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert action == "STOP" and cause == "reference_unconfirmed"
    assert not r.commit(r.ticket(), action, pytest.fail, evidence=cause)
    assert r.active == initial and r.submitted == 2


def test_never_walk_on_a_distant_name_alone(runtime, frame, monkeypatch):
    r = runtime
    plan, policy = proposal(r, frame, "no", "yes", "yes")
    plan.bearing = 0.01
    plan._locate = lambda *args: (500, 500)
    _, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_turn"
    metrics = {"distance_m": 1.9, "clearance_m": None, "bearing": 0.03, "near": False}
    monkeypatch.setattr("nav.revisit.range_check", lambda *args: metrics)
    assert plan.next(policy, r.ticket(), r.boundary) == ("STOP", "reference_unconfirmed")
    metrics["clearance_m"] = 0.65
    action, reason = plan.next(policy, r.ticket(), r.boundary)
    assert reason == "reference_approach"
    assert math.hypot(*action["parameters"]["points"][0][:2]) == pytest.approx(0.41)


@pytest.mark.parametrize(
    "distance,surface,near",
    [(0.8, 0.65, True), (NEAR_M, 0.96, True), (1.11, None, False), (1.06, 0.39, False), (1.9, 0.42, False)],
)
def test_estimated_range_and_front_obstruction(runtime, frame, monkeypatch, distance, surface, near):
    class StubScan:
        def __init__(self, image):
            pass

        def scan(self, angle, width):
            return surface, 0.6

        def capacity(self, angle):
            return 0

    monkeypatch.setattr("nav.revisit.Corridor", StubScan)
    monkeypatch.setattr("nav.revisit.point_on_ground", lambda *args: (distance, 0, 0.7))
    result = range_check(frame(290), (500, 500), StubDepth)
    assert result["near"] is near


def test_unknown_range_cannot_succeed(runtime, frame, monkeypatch):
    r = runtime
    previous = r.active
    plan, policy = proposal(r, frame, "yes")
    visit = r.active
    plan._locate = lambda *args: (500, 500)
    monkeypatch.setattr("nav.revisit.range_check", lambda *args: {"error": "OSError"})
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_unconfirmed"
    assert not r.commit(r.ticket(), action, pytest.fail, evidence=cause)
    assert r.active == previous and visit.review == "visible" and visit.state == "cancelled"
    assert visit.review_anchor == "obs-180" and "没能确认已靠近" in r.dialogue[-1]["text"]


def test_hold_during_match_does_not_count_as_a_move(runtime, frame):
    r = runtime
    plan, policy = proposal(r, frame, "unknown")
    ticket = r.ticket()
    original = policy._reference_stop

    def delay(*args):
        result = original(*args)
        r.command(Command(kind="hold"))
        return result

    policy._reference_stop = delay
    action, cause = plan.next(policy, ticket, r.boundary)
    assert not r.commit(ticket, action, pytest.fail, evidence=cause)
    assert plan.moves == 0 and r.state == "HELD"
    assert r.active.report_id and r.active.state == "paused"


def test_yes_about_old_picture_without_new_location_keeps_looking(runtime, frame):
    r = runtime
    plan, policy = proposal(r, frame, "yes")
    plan._locate = lambda *args: None
    plan.bearing = math.radians(-35)
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_turn"
    assert action["parameters"]["angle_deg"] < 0
    assert not r.active.review_anchor and r.active.review == "turning"


def test_angle_hint_uses_only_contiguous_completed_history(frame):
    from nav.revisit import since_observation
    from nav.xvi_action import turn

    right = turn(-math.pi / 2)
    legs = [(frame(0), frame(150), right, "completed"), (frame(150), frame(350), right, "completed")]
    assert since_observation(legs, frame(75), frame(350)) == pytest.approx(-math.radians(135))
    assert since_observation(legs, frame(250), frame(350)) == pytest.approx(-math.radians(45))
    assert since_observation(legs[1:], frame(75), frame(350)) is None
    assert since_observation(legs, frame(75), frame(380)) is None
    legs[-1] = (frame(150), frame(350), right, "failed")
    assert since_observation(legs, frame(75), frame(350)) is None


def test_after_two_right_turns_seek_left_without_translation(runtime, frame, monkeypatch):
    from nav.xvi_action import turn

    r = runtime
    plan, policy = proposal(r, frame, "no")
    plan.reference = frame(55)
    plan._locate = lambda *args: (852, 738)
    monkeypatch.setattr("nav.revisit.range_check", lambda *a: {"distance_m": 0.71, "near": True})
    for i in (0, 90):
        r.recent_legs.append((frame(i), frame(i + 90), turn(-math.pi / 2), "completed"))
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_turn" and action["parameters"]["angle_deg"] > 60
    assert not plan.may_correct and not r.active.review_anchor
    assert not r.active.review_distance_m


def test_no_reverse_when_distant_object_left_view(runtime, frame, monkeypatch):
    r = runtime
    plan, policy = proposal(r, frame, "no")
    plan._locate = lambda *args: (215, 569)
    monkeypatch.setattr("nav.revisit.range_check", lambda *a: {"distance_m": 2.04, "obstructed": False})
    monkeypatch.setattr("nav.revisit.correction", lambda *a: pytest.fail("attempted reverse"))
    r.recent_legs.append((frame(0), frame(180), fit_prefix([(0.51, 0, 0)]), "completed"))
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_turn" and action["parameters"]["angle_deg"] > 0
    assert not plan.may_correct


def test_oblique_obstruction_triggers_a_new_view(runtime, frame, monkeypatch):
    r = runtime
    plan, policy = proposal(r, frame, "yes")
    plan._locate = lambda *args: (765, 185)
    metrics = {"distance_m": 1.65, "bearing": -0.43, "clearance_m": 0, "obstructed": True}
    monkeypatch.setattr("nav.revisit.range_check", lambda *a: metrics)
    action, cause = plan.next(policy, r.ticket(), r.boundary)
    assert cause == "reference_turn" and action["parameters"]["angle_deg"] < 0
