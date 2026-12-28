"""ABotN adapter boundaries, including optional checks against the installed official SDK."""

import io
import json
import math
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from adapters.abotn import catalog
from adapters.abotn.driver import config, metrics
from adapters.abotn.policy import PointPolicy, waypoints
from evaluation import abotn
from memory.journal import Journal
from nav.lightnav import Navigator, point_prompt
from nav.xvi_action import fit_prefix, turn
from tests.test_navigation import Socket


@pytest.fixture
def sdk(monkeypatch):
    if not (catalog.UPSTREAM / "abotn_evaluator").is_dir():
        pytest.skip("optional ABotN evaluator is not installed")
    monkeypatch.syspath_prepend(str(catalog.UPSTREAM))
    monkeypatch.setattr("sys.dont_write_bytecode", True)


def test_catalog_order_per_split_and_resource_preflight(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "DATA", tmp_path)
    monkeypatch.setattr(catalog, "SCENES", tmp_path)
    for name in catalog.SPLITS.values():
        scene = tmp_path / name / "annotations/s1"
        scene.mkdir(parents=True)
        for i in (2, 10, 1):
            (scene / f"traj_{i}.json").write_text('{"label":{"extend":{"goal_label":"入口"}}}')
    tasks = catalog.select("all", [2, 1])
    assert [r.number for r in tasks] == [
        "outdoor:0001",
        "outdoor:0002",
        "indoor:0001",
        "indoor:0002",
        "poi:0001",
        "poi:0002",
    ]
    assert tasks[1].task == "traj_10"
    assert [r.poi for r in tasks] == ["", "", "", "", "入口", "入口"]
    for indices in ([4], [0], [1, 1], []):
        with pytest.raises(ValueError):
            catalog.select("poi", indices)
    with pytest.raises(FileNotFoundError, match="occ_map"):
        tasks[0].check_resources()
    with pytest.raises(ValueError):
        abotn.run_path("../bad")


def test_pointnav_updates_goal_per_request(frame):
    sock = Socket()
    nav = Navigator(connect_fn=lambda *a, **kw: sock, camera="pinhole")
    nav.reset("session", "walk")
    for i, goal in enumerate(((2.0, -1.234), (0.5, 1.0))):
        nav.predict(frame(i), point_goal=goal)
    assert sock.sent[1]["data"] == {"camera": "pinhole"}
    assert [d["data"]["instruction"] for d in sock.sent[2:]] == [
        "Go to the point [2.00, -1.23, 0.00].",
        "Go to the point [0.50, 1.00, 0.00].",
    ]
    with pytest.raises(ValueError):
        nav.predict(frame(2), point_goal=(math.nan, 0))
    assert len(sock.sent) == 4


@pytest.mark.parametrize(("poi", "count"), [(True, 3), (False, 2)])
def test_waypoints_and_explicit_stop(poi, count):
    action = fit_prefix([(i / 10, 0, 0) for i in range(1, 8)])
    wire = waypoints(action, poi)
    assert len(wire["waypoint"]) == count
    assert wire["waypoint"][-1] == pytest.approx([0, 0.55])
    assert not wire["arrive"]
    rotate = waypoints(turn(-math.pi / 2), poi)
    assert rotate["waypoint"] == [[0, 0]] and not rotate["arrive"]
    assert rotate["directions"][0] == pytest.approx([0, -1])
    assert waypoints("STOP", poi) == dict(waypoint=[[0, 0]], directions=[[1, 0]], arrive=True)


def test_motion_agrees_with_official_transform(sdk):
    from abotn_evaluator.point_goal.evaluator import PointGoalEvaluator

    pose = np.array([[0.0, -1, 0, 3], [1, 0, 0, 4], [0, 0, 1, 1], [0, 0, 0, 1]])
    wire = waypoints(fit_prefix([(0.4, 0.1, 0.25)]), False)
    result = PointGoalEvaluator.get_pred_poses(
        np.asarray(wire["waypoint"]),
        np.asarray(wire["directions"]),
        SimpleNamespace(get_last_pose=lambda: pose),
    )[-1]
    assert result[:3, 3] == pytest.approx([2.9, 4.4, 1])
    assert result[:2, 0] == pytest.approx([-math.sin(0.25), math.cos(0.25)])
    assert config("indoor").collision_threshold == 1
    assert config("outdoor").collision_threshold == 3
    assert config("poi").resolve_collision_mode() == "hard"


def test_point_policy_finishes_last_action_without_extra_prediction(sdk, tmp_path):
    sock = Socket()
    nav = Navigator(connect_fn=lambda *a, **kw: sock, camera="pinhole")
    journal = Journal("test", 3, tmp_path)
    log = io.StringIO()
    policy = PointPolicy(journal, log, poi=True, arc=0.55, navigator=nav)
    image = Image.new("RGB", (720, 640))
    obs = SimpleNamespace(
        step_count=0,
        images={"front": image},
        target_position=(2.1, 0),
        poi_name="private",
        occ_map=object(),
        position=object(),
    )
    try:
        policy.reset()
        with pytest.raises(RuntimeError):
            policy.reset()
        action = policy.predict(obs)
        assert np.allclose(action.waypoint, [[0.0, 0.3]])
        with pytest.raises(ValueError, match="out-of-order"):
            policy.predict(obs)
        policy.finish(image, "stop")
    finally:
        policy.close()
        journal.close()
    assert set(sock.sent[-1]["data"]) == {"seq", "image", "instruction"}
    assert sock.sent[-1]["data"]["instruction"] == point_prompt(2.1, 0)
    assert json.loads(log.getvalue())["frame_step"] == 0
    events = [e.kind for e in journal.events]
    for kind in ("observation.decision", "action.submitted", "action.completed", "observation.terminal"):
        assert events.count(kind) == 1
    assert events[-1] == "episode.ended" and not journal.events[-1].payload["unconfirmed_action"]
    assert len(list((tmp_path / "frames").glob("*.jpg"))) == 2


@pytest.mark.parametrize(
    ("split", "hits", "passed"),
    [
        ("outdoor", 2, True),
        ("outdoor", 3, False),
        ("indoor", 1, False),
        ("indoor", 0, True),
        ("poi", 1, False),
        ("poi", 0, True),
    ],
)
def test_collision_aware_scores_and_invalid_runs(split, hits, passed):
    task = catalog.Task(split, 1, "scene", "traj_1", "door" if split == "poi" else "", "sha")
    raw = dict(
        episode_id="scene",
        task_id="traj_1",
        steps=4,
        distance_to_goal=0.3,
        travel_length=4,
        success=True,
        spl=0.8,
        status="stop",
    )
    if split == "poi":
        raw.update(
            success=passed,
            spl=0.8 * passed,
            status="stop" if passed else "collision",
            metrics=dict(collision_mode="hard", poi_name="door", collision_count=hits),
        )
    else:
        raw.update(metrics=dict(success_new=passed, spl_new=0.8 * passed, path_collision_count=hits))
    row = metrics(task, raw)
    assert (row["success"], row["spl"], row["collisions"]) == (int(passed), 0.8 * passed, hits)
    with pytest.raises(RuntimeError, match="unscored"):
        metrics(task, {**raw, "status": "render_error"})
    with pytest.raises(ValueError):
        metrics(task, {**raw, "episode_id": "unrelated"})


def test_motion_audit_handles_tilt_and_rejects_wrong_coordinates():
    poses = [dict(x=1, y=2, r00=0.98, r01=0, r10=0, r11=1), dict(x=1.49, y=2.1)]
    step = dict(target_position=[0.98, 0.1], prompt=point_prompt(0.98, 0.1), waypoint=[[-0.1, 0.5]])
    abotn.verify_motion(poses, [step], 0.51)
    with pytest.raises(ValueError, match="distance"):
        abotn.verify_motion(poses, [step], 0.50)
    with pytest.raises(ValueError, match="displacement"):
        abotn.verify_motion(poses, [{**step, "waypoint": [[0.1, 0.5]]}], 0.51)
    with pytest.raises(ValueError, match="relative"):
        abotn.verify_motion(poses, [{**step, "prompt": "wrong"}], 0.51)
