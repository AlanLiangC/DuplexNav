import math

import pytest

from nav.geometry import Estimate, Pose
from nav.relocalization import Fix, agree, localize, proposal
from nav.trail import View


def test_only_independent_consistent_views_support_relocalization():
    a = Fix(25, Pose(), Pose(0.2, 0, math.pi - 0.03), 32, 4)
    b = Fix(39, Pose(0.5), Pose(0.22, 0.08, -math.pi + 0.03), 28, 4)
    assert agree([]) is None
    assert agree([a, a]) is None
    assert agree([a, Fix(26, Pose(0.03), a.pose, 91, 20)]) is None
    result = agree([a, b])
    assert result.votes == 2
    assert result.pose.x == pytest.approx(0.21)
    assert abs(result.pose.yaw) == pytest.approx(math.pi)


def test_two_ambiguous_clusters_do_not_correct_the_route():
    fits = [
        Fix(1, Pose(), Pose(0.1, 0, 0.1), 40, 8),
        Fix(2, Pose(0.4), Pose(0.2, 0, 0.1), 40, 8),
        Fix(3, Pose(2.0), Pose(2, 0), 38, 7),
        Fix(4, Pose(2.4), Pose(2.1, 0), 37, 7),
    ]
    assert agree(fits[:3]).votes == 2
    assert agree(fits) is None
    assert agree(fits[::-1]) is None


def test_fix_does_not_imply_arrival_or_use_inconsistent_matching(monkeypatch):
    cams = [View(Pose(i), i, i) for i in [1, 2, 3, 4]]

    def observation(x, y):
        return Estimate(Pose(2 - x), 44, 30, 72, 1.1)

    monkeypatch.setattr("nav.relocalization.relative_pose", observation)
    assert localize(cams, 0, Pose(7.0)) is None
    result = localize(cams, 0, Pose(2.4))
    assert result.pose.x == pytest.approx(2)
    assert result.votes == 3
    assert proposal(cams[0], observation(1, None), Pose(2, 0, 2.2)) is None
    assert proposal(cams[1], Estimate(Pose(), 60, 16, 90, 1), Pose(2)) is None
    assert proposal(cams[1], Estimate(Pose(), 80, 32, 20, 1), Pose(2)) is None
    assert proposal(cams[1], Estimate(Pose(), 80, 32, 90, 3.0), Pose(2)) is None
