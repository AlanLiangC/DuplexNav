from types import SimpleNamespace

import pytest

from nav.geometry import Estimate, Pose, motion_prior
from nav.trail import Corridor, Trail, View
from nav.visual_return import VisualReturn, back_to_view, registered_offset
from tests.test_geometry import view


def test_reverse_is_a_new_short_motion_in_the_live_base():
    offset = Pose(0.61, 0.10, 0.12)
    action = back_to_view(offset, 0.25)
    assert action["parameters"]["reverse"]
    proposal = motion_prior(action)
    assert proposal.length == pytest.approx(0.25)
    assert offset.then(proposal).length == pytest.approx(offset.length - 0.25)
    for unseen in (Pose(-0.6), Pose(0.2, 0.4), Pose(1.4), Pose(0.5, 0.0, -2.1)):
        assert back_to_view(unseen, 0.55) is None


def test_no_reverse_on_unconfirmed_outbound_view(monkeypatch):
    t = Trail()
    t.origin = View(Pose(), view(), 0)
    t.route = [t.origin]
    t.pose = Pose(0.54)
    t.view = View(t.pose, view(), 100)
    t.free = Corridor(t.view.image)
    assert registered_offset(t.origin, t.view) is None
    plan = VisualReturn(t)
    command, _ = plan.next(t, 0.55)
    assert "reverse" not in command["parameters"]
    match = Estimate(Pose(0.49, 0.01, 0.04), 60, 51, 112, 0.66, "rgb_pnp")
    monkeypatch.setattr("nav.visual_return.relative_pose", lambda *_: match)
    plan = VisualReturn(t)
    command, reason = plan.next(t, 0.55)
    assert reason == "home_visual_step"
    assert motion_prior(command).length < 0.46
    assert command["parameters"]["reverse"]
    assert plan.registration["reference_step"] == 0
    t.pose = Pose(0.19)
    t.view = View(t.pose, view(), 200)
    match = Estimate(Pose(0.18, 0.03, 0.04), 60, 48, 106, 0.55, "rgb_pnp")
    assert plan.next(t, 0.55) == ("STOP", "home_rgb_match")


@pytest.mark.parametrize("inliers,pose", [(11, Pose(0.58)), (60, Pose(0.35, 0.0, -0.75)), (40, Pose(-0.7))])
def test_inconsistent_relocalization_is_discarded(monkeypatch, inliers, pose):
    saved = SimpleNamespace(image=view(), pose=Pose())
    live = SimpleNamespace(image=view(), pose=Pose(0.58))
    monkeypatch.setattr(
        "nav.visual_return.relative_pose", lambda *_: Estimate(pose, 60, inliers, 108, 1.23, "rgb_pnp")
    )
    assert registered_offset(saved, live) is None
