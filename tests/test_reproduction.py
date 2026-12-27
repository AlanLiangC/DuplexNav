import hashlib
from types import SimpleNamespace

import pytest

from brain.intents import plan_stages
from contracts.messages import RunSpec
from evaluation import runner
from evaluation.lab_sweep import matched
from gateway import previews
from memory.journal import load, save
from nav.geometry import Estimate, Pose
from nav.registration import refine
from nav.trail import Corridor, ReturnPlan, Trail, stride
from tests.test_geometry import view


@pytest.mark.parametrize(
    "text,count",
    [
        ("Walk toward the table and pass the window. Turn right and stop beside the shelf.", 1),
        (
            "Leave past the arch. Visit the tall black case. Return toward the entrance and stop beside the mirror.",
            2,
        ),
        ("First approach the lamp. Next approach the mug. Walk past the stool and stop at the chair.", 3),
        (
            "Go inside and first approach the red apron. Pass the doorway and approach the sink. Approach the bowl. Stop near the window.",
            4,
        ),
        ("Approach the door and turn left. Stop by the lamp.", 1),
    ],
)
def test_explicit_visits_retain_all_approach_landmarks(text, count):
    stages = plan_stages(text)
    assert " ".join(stages) == text
    assert len(stages) == count
    assert len(plan_stages(text, explicit_visits=False)) == 1


def test_blocked_return_can_move_after_side_inspection():
    t = Trail()
    t.pose = Pose(0.93, 0.0, 3.14159)
    t.route = [SimpleNamespace(pose=Pose(x=x)) for x in (0, 0.55, 0.93)]
    t.free = Corridor(view(depth=0.3))
    plan = ReturnPlan(t)
    a, why = plan.next(t, 0.55)
    assert why == "home_reobserve" and a["parameters"]["operation"] == "turn"
    t.free = Corridor(view())
    a, why = plan.next(t, 0.55)
    assert why == "home_side_step" and "points" in a["parameters"]


def test_registration_accepts_supported_recoil_and_rejects_a_jump(monkeypatch):
    import nav.registration as reg

    a, b = view(), view()
    monkeypatch.setattr(reg, "integrate", lambda *_: Estimate(Pose(0.5), 0, 0))

    def observation(x):
        return Estimate(Pose(x, 0.01, 0.1), 80, 70, 84, 1.2, "bidirectional")

    monkeypatch.setattr(reg, "register_pair", lambda *_: observation(-0.36))
    action = stride(0.5, 0, 0.55)
    assert refine(a, b, action, [], None).delta.x < 0
    monkeypatch.setattr(reg, "register_pair", lambda *_: observation(-4.0))
    assert refine(a, b, action, [], None).delta.x == 0.5


def test_shared_triggers_keep_different_denominators():
    h = dict(key="third", number=3, ms=325, positive=True, applied=True)
    a = matched({}, dict(arc025=[h, {**h, "number": 6}], arc055=[{**h, "ms": 451}]))[0]
    assert a["n"] == 1 and a["delta"]["ms"]["mean"] == 126


def test_overlay_needs_matching_release_and_file_checksum(monkeypatch, tmp_path):
    jpeg = b"reset"
    name = hashlib.sha256(jpeg).hexdigest()
    monkeypatch.setattr(previews, "catalog", lambda: dict(fingerprint="expected"))
    doc = dict(step=0, dataset="wrong", files={"123": name})
    photo = tmp_path / (name + ".jpg")
    photo.write_bytes(jpeg)
    save(tmp_path / "index.json", doc)
    assert not previews.available(tmp_path)
    save(tmp_path / "index.json", dict(doc, dataset="expected"))
    previews._verified.cache_clear()
    assert previews.picture(123, tmp_path) == jpeg
    assert previews.picture(99, tmp_path) is None
    photo.write_bytes(b"not reset")
    with pytest.raises(ValueError):
        previews.picture(123, tmp_path)


def fake_record(n):
    return dict(number=n, scene="scene", family="single", sdk_id=f"id-{n}", instruction=f"find {n}")


def test_frozen_repeat_and_manifest_tamper_detection(monkeypatch, tmp_path):
    monkeypatch.setattr(
        runner, "catalog", lambda: dict(release="abc", fingerprint="xyz", sdk_list_verified=True)
    )
    monkeypatch.setattr(runner, "episode", fake_record)
    monkeypatch.setattr(runner, "RUNS", tmp_path)
    monkeypatch.setattr(runner, "LOCAL", tmp_path / "local")
    monkeypatch.setattr(runner, "summarize", lambda *args, **kwargs: None)
    spec = RunSpec(mode="home10_eval", episode_ids=[1, 3], policy_profile="duplex")
    source = runner.create_run(spec, run_id="one")
    copy = runner.repeat_run(source, run_id="two", episodes=[3])
    m, s = runner.validated(copy)
    assert s.episode_ids == [3] and s.request_id != spec.request_id
    assert m["repeated_from"]["run_id"] == "one"
    assert runner.source_hash(source / "source") == runner.source_hash(copy / "source")
    with pytest.raises(ValueError):
        runner.repeat_run(source, episodes=[2])
    (copy / "source/nav/spatial.py").write_text("broken")
    with pytest.raises(RuntimeError, match="source snapshot"):
        runner.validated(copy)
    path = source / "manifest.json"
    config = load(path)
    config["spec"]["seed"] = 0
    save(path, config)
    with pytest.raises(RuntimeError, match="configuration"):
        runner.validated(source)


def test_legacy_eval_only_accepts_unused_new_services():
    spec = RunSpec(mode="home10_eval", episode_ids=[1], policy_profile="duplex")
    old = {"inputs": {"nav": {"revision": "a"}}}
    current = {"inputs": {"nav": {"revision": "a"}, "moge": {"revision": "b"}}}
    assert runner.same_versions(old, current, spec)
    assert not runner.same_versions(old, current)
    current["inputs"]["nav"]["revision"] = "c"
    assert not runner.same_versions(old, current, spec)


def test_dispatch_stripes_the_long_tail_instead_of_batching_one_family(monkeypatch):
    monkeypatch.setattr(runner, "episode", fake_record)
    chunks = runner.shard(list(range(40)), 4)
    assert sorted(i for arr in chunks for i in arr) == list(range(40))
    assert all(any(i >= 36 for i in arr) for arr in chunks)
