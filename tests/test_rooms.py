"""Doorway guidance is episode-local and requires current visual floor support."""

import json
import math
from types import SimpleNamespace

import pytest

from brain.passages import Opening, survey
from nav.geometry import Pose, motion_prior
from nav.rooms import Door, RoomGuide, doorway
from nav.trail import Corridor, Trail, View
from tests.test_geometry import view


def hint(x=660, y=740, side="right", room="unknown", fit="possible", confidence=0.90):
    return Opening(threshold=(x, y), side=side, room=room, fit=fit, confidence=confidence)


def observed(*, depth=None, floor=True):
    trail = Trail()
    image = view(depth=depth, floor=floor)
    trail.view = View(trail.pose, image, 0)
    trail.free = Corridor(image)
    return trail


def test_survey_passes_only_pixels_and_user_goal(frame):
    image = frame(40)
    cues = [hint(), hint(436, 820, "ahead", "corridor")]

    def call(messages, *, limit):
        assert limit <= 256
        [picture, request] = messages[1]["content"]
        assert picture["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert request["text"] == "Search goal: Find the bed."
        return json.dumps({"openings": [c.model_dump() for c in cues], "evidence": "有两处开口。"})

    result = survey(SimpleNamespace(_call=call), "Find the bed.", image)
    assert result.survey.openings == cues and result.log()["evidence_frame_ids"] == [image.observation_id]
    assert result.log()["openings"][0]["fit"] == "possible"


@pytest.mark.parametrize(
    "output",
    [
        "go to the door",
        '{"openings":[],"evidence":"a","command":"stop"}',
        '{"openings":[{"side":"walk","room":"kitchen"}],"evidence":"b"}',
        '{"openings":[{"threshold":[2304,500],"confidence":1,"side":"left","room":"other","fit":"likely"}],"evidence":"test"}',
    ],
)
def test_bad_survey_does_not_create_opening(output, frame):
    v = SimpleNamespace(_call=lambda *args, **kw: output)
    result = survey(v, "Search", frame(13))
    assert not result.survey.openings and result.error
    assert not result.log()["evidence_frame_ids"]


def test_gate_requires_support_and_confidence():
    t = observed()
    gate = doorway(t, hint(), 0)
    assert gate.side and gate.gate[0] > 0 and gate.gate[1] < 0
    assert gate.position(-0.6)[1] > gate.gate[1] > gate.position(0.6)[1]
    assert not doorway(t, hint(confidence=0.5), 0)
    assert not doorway(observed(floor=False), hint(), 0)
    t.pose = Pose(0.2, -0.4, math.pi / 2)
    left = doorway(t, hint(340, side="left"), 1)
    assert left.yaw > 2.7 and left.gate[0] < 0 < left.gate[1]


def test_side_gate_approaches_clear_ground_before_turn():
    t = observed()
    guide = RoomGuide()
    door = Door((1.6, -0.65), -math.pi / 2, True, "unknown", "possible", "v", 1)
    guide.openings.append(door)
    for i in range(1, 4):
        action, reason = guide.follow(t, i, 0.54, recovery=True)
        assert reason == "approach_opening"
        proposal = motion_prior(action)
        assert abs(proposal.bearing) < 0.2 and 0 < proposal.length <= 0.54
        t.pose = t.pose.then(proposal)
        t.positions.append(t.pose)
    action, reason = guide.follow(t, 4, 0.55)
    assert reason == "face_opening"
    assert -90 <= action["parameters"]["angle_deg"] < -55
    t.pose = t.pose.then(motion_prior(action))
    action, reason = guide.follow(t, 5, 0.55)
    assert reason == "enter_opening" and motion_prior(action).length <= 0.55
    t.pose = Pose(1.62, -1.05, -1.53)
    assert not guide.follow(t, 6, 0.55)
    assert door.gate in guide.done


def test_gate_no_clear_walk_or_repeated_sweeps():
    t = observed()
    guide = RoomGuide()
    assert guide.needs_survey(t, 0)
    [door] = guide.observe(t, 0, [hint(), hint()])
    assert not guide.needs_survey(t, 1)
    assert len(guide.openings) == 1
    t.blocks = 2
    assert guide.follow(t, 1, 0.55, recovery=True) is None
    assert not guide.openings
    assert not guide.observe(t, 2, [hint()])
    assert door.gate in guide.done
    wall = observed(depth=0.25)
    guide.openings = [Door((1.1, 0), 0, False, "study", "likely", "v", 2)]
    assert guide.follow(wall, 3, 0.55) is None


def test_passed_gate_is_not_recrawled():
    t = observed()
    guide = RoomGuide()
    candidate = doorway(t, hint(), 0)
    t.positions.append(Pose(*candidate.position(0.62)))
    assert not guide.observe(t, 0, [hint()])
    assert not guide.follow(t, 0, 0.55, recovery=True)


def test_find_an_aisle_off_the_direct_line(monkeypatch):
    trail = observed()
    guide = RoomGuide()
    gate = Door((3.61, -1.31), -0.35, False, "corridor", "possible", "test", 0)
    guide.openings.append(gate)

    # Furniture blocks the shortest line to a visible door. Only a narrow
    # band of support to the other side is visible in the first image.
    monkeypatch.setattr(trail.free, "capacity", lambda a: 0.63 if 43 <= math.degrees(a) <= 55 else 0)
    action, cause = guide.follow(trail, 0, 0.55)
    assert cause == "face_opening" and action["parameters"]["angle_deg"] > 40
    trail.pose = trail.pose.then(motion_prior(action))
    monkeypatch.setattr(trail.free, "capacity", lambda a: 0.7 if -25 <= math.degrees(a) <= 0 else 0)
    step, cause = guide.follow(trail, 1, 0.55)
    assert cause == "approach_opening"
    assert 0.4 < motion_prior(step).length <= 0.55
    assert not step["parameters"].get("reverse")


@pytest.mark.parametrize("supported", [True, False])
def test_low_view_needs_fresh_support(monkeypatch, supported):
    trail = observed()
    guide = RoomGuide()
    guide.openings = [Door((2.5, 0), 0, False, "corridor", "possible", "image", 0)]
    monkeypatch.setattr(trail.free, "capacity", lambda a, width=0.22: 0.73 if width < 0.22 else 0)
    action, cause = guide.follow(trail, 0, 0.55)
    assert cause == "inspect_aisle"
    assert not motion_prior(action).length
    assert not guide.recheck(trail, 0.55)
    guide.committed(cause)
    assert not guide.recheck(trail, 0.55)
    low = view(depth=None if supported else 0.23, pitch=-18, identity="low")
    trail.view = View(trail.pose, low, 1)
    trail.free = Corridor(low)
    action, cause = guide.recheck(trail, 0.24)
    if supported:
        assert cause == "short_aisle" and 0 < motion_prior(action).length <= 0.24001
        guide.committed(cause)
        action, cause = guide.recheck(trail, 0.24)
    assert cause == "opening_floor" and motion_prior(action).length == 0
    guide.committed(cause)
    assert not guide.recheck(trail, 0.55)


def test_doorway_search_is_explicit_and_spatial_only():
    from pydantic import ValidationError

    from contracts.messages import RunSpec
    from nav.spatial import SpatialSupervisor

    args = dict(mode="home10_eval", episode_ids=[1], policy_profile="duplex_spatial")
    normal = RunSpec(**args)
    assert not normal.room_search and "room_search" not in normal.model_dump()
    assert not SpatialSupervisor().room_search
    experimental = RunSpec(**args, room_search=True)
    assert RunSpec.model_validate_json(experimental.model_dump_json()).room_search
    assert SpatialSupervisor(room_search=True).room_search
    with pytest.raises(ValidationError):
        RunSpec(**args, room_search="yes")
    with pytest.raises(ValidationError):
        RunSpec(**dict(args, policy_profile="duplex"), room_search=True)


def test_partial_hallway_remains_worth_looking_at_after_passing_a_room():
    t = observed()
    g = RoomGuide()
    front = Door((0.75, 0), 0, False, "living", "possible", "first", 0)
    ahead = Door((2.4, -0.2), 0, False, "kitchen", "unlikely", "now", 6)
    side = Door((1.5, -3), -1.68, True, "corridor", "possible", "side", 2)
    g.openings = [front, side, ahead]
    g.current = front
    step, why = g.follow(t, 6, 0.55)
    assert g.current is side and why == "face_side_room"
    assert motion_prior(step).yaw < -0.9 and motion_prior(step).length == 0
    assert front.gate in g.done and side.gate not in g.done
    g.last = 6
    assert g.needs_survey(t, 7)
