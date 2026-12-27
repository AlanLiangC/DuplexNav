import asyncio
import secrets
from types import SimpleNamespace

import httpx
import pytest

from brain.intents import classify, plan_stages
from brain.observer import Observer
from contracts.messages import Command, Intervention
from evaluation.frame_audit import gaps
from evaluation.runner import same_versions
from gateway.access import instance_proof
from gateway.local_client import verify_instance
from nav.geometry import Pose
from nav.trail import SideApproach
from runtime.controls import Feed
from tests.test_observer import Replies


@pytest.mark.parametrize(
    "text,intent",
    [
        ("我想去餐厅。", "replace"),
        ("到哪里了？", "query"),
        ("顺便问一下，刚才在那里看到开关了吗？", "query"),
        ("Can you see a stop sign?", "query"),
        ("我想先去厨房，不对，去阳台", "replace"),
        ("顺便告诉我有没有红色椅子", "monitor"),
        ("当前目标旁边有没有桌子？", "query"),
    ],
)
def test_movement_and_visual_intent_are_distinct(text, intent):
    result = classify(Command(text=text))
    assert result.intent == intent
    if "不对" in text:
        assert result.text == "去阳台"


def test_earlier_views_and_references_are_specific(runtime, frame):
    r = runtime
    memory = r.memory
    assert not memory.select("刚才在看什么").frames
    assert not memory.select("暂停时看到了什么").frames
    r.observe(frame(50, (240, 0, 0)), decision=False)
    memory.remember("chair", memory.latest, 0.93, "一把红色的椅子。")
    r.observe(frame(80, (0, 240, 0)), decision=False)
    previous = memory.pin(memory.latest)
    r.observe(frame(110, (0, 0, 240)), decision=True)

    def chosen(text, **kwargs):
        return [f.step_id for f in memory.select(text, **kwargs).frames]

    assert chosen("刚才的画面和现在一样吗？") == [80, 110]
    assert chosen("刚才那把椅子是什么颜色的？") == [50]
    assert chosen("起点有几张桌子？") == [0]
    assert chosen("你提到的是哪把椅子？", cited="obs-50") == [50]
    assert chosen("中断位置旁边有什么？", resume=previous) == [80]
    assert chosen("上一阶段有窗户吗", stage=previous) == [80]
    assert chosen("能看到椅子吗") == [110]
    assert not chosen("暂停时能看到椅子吗", resume="other-episode")


@pytest.mark.parametrize(
    "question,steps",
    [
        ("你还记得我们从哪儿出发吗？", None),
        ("现在要去哪儿？", None),
        ("起点画面里有什么？", [0]),
        ("起点和现在的视野有什么区别？", [0, 50]),
        ("刚才有什么？", [0]),
        ("中断位置附近能看到谁？", []),
        ("目标旁边是什么颜色？", [50]),
    ],
)
def test_question_uses_only_expected_evidence_and_keeps_ticket(runtime, frame, question, steps):
    r = runtime
    r.observe(frame(50, (0, 210, 0)), decision=True)
    ticket = r.ticket()
    receipt = r.command(Command(text=question))
    assert receipt["intent"] == "query" and receipt["needs_vision"] == (steps is not None)
    vision = Replies("yes")
    observer = Observer(r, vision, "off")
    try:
        if steps is not None:
            observer.ask(question, receipt["revision"])
            observer.interactive.shutdown(wait=True)
            if steps:
                assert [f.step_id for f in vision.calls[0][1]] == steps
                assert r.dialogue[-1]["evidence_ids"] == [f"obs-{i}" for i in steps]
            else:
                assert not vision.calls and r.dialogue[-1]["cause"] == "no_evidence"
        assert ticket == r.ticket()
    finally:
        observer.close()


def test_expired_watch_rejects_late_evidence_and_can_be_renewed(runtime, frame):
    r = runtime
    request = "沿途留意开关"
    r.command(Command(text=request))
    monitor = next(iter(r.monitors.values()))
    monitor.until_s = 0.5
    vision = Replies("yes", delayed=True)
    observer = Observer(r, vision, "hybrid")
    try:
        observer.consider()
        assert vision.started.wait(2)
        r.observe(frame(50), decision=False)
        vision.wait.set()
        observer._pending.result(timeout=2)
        assert monitor.expired and not monitor.observations
        assert any(e.kind == "monitor.expired" for e in r.journal.events)
        assert any(e.kind == "vision.result" and e.payload["stale"] for e in r.journal.events)
        r.command(Command(text=request))
        assert not next(iter(r.monitors.values())).expired
    finally:
        vision.wait.set()
        observer.close()


def test_walk_and_stage_triggers_wait_for_held_boundary(runtime):
    r = runtime
    pause = Intervention(
        after_action=1, after_walk=1, min_stage=2, command=Command(kind="hold"), expect="hold"
    )
    go = Intervention(
        after_action=1,
        after_walk=1,
        min_stage=2,
        when_held=True,
        command=Command(kind="resume"),
        expect="resume",
    )
    feed = Feed(r, None, [pause, go], r.command)
    r.submitted = 2
    feed.poll()
    assert not r.receipts
    r.active.stage = 1
    feed.poll()
    assert not r.receipts
    r.walks = 1
    feed.poll()
    assert r.state == "HELD" and len(r.receipts) == 1
    feed.poll()
    feed.poll()
    assert r.state == "RUNNING" and len(r.receipts) == 2


def test_all_coverage_descriptions_are_kept_separate():
    parts = plan_stages(
        "Find every red door, every tall light and every white curtain in this scene. Approach every matching object."
    )
    assert len(parts) == 3 and all("every" in g for g in parts)


def test_metadata_migration_never_accepts_new_model_versions():
    old = {"inputs": {"vision": {"repo": "Qwen3.8-27B", "revision": "a"}}, "upstream": {}}
    current = {
        "inputs": {"vision": {"repo": "models/Qwen/Qwen3.8-27B", "revision": "a"}},
        "upstream": {"Speech-097dfe9e2f": "097dfe9e2f"},
    }
    assert same_versions(old, current)
    current["inputs"]["vision"]["revision"] = "b"
    assert not same_versions(old, current)
    assert old["inputs"]["vision"]["repo"] == "Qwen3.8-27B"


def test_progress_audit_is_per_adjacent_interval():
    rows = [(0, 0), (10, 0.2), (25, 0.5), (45, 0.9)]
    counts = list(gaps(rows, {0, 45}))
    assert [r["where"] for r in counts] == ["after_decision", "between_progress", "before_decision"]
    assert [r["missing"] for r in counts] == [1, 2, 3]
    with pytest.raises(ValueError):
        list(gaps(rows, {20}))


def test_side_route_needs_fresh_support():
    trail = SimpleNamespace(
        pose=Pose(),
        novelty=lambda *_: 1,
        blocks=0,
        free=SimpleNamespace(scan=lambda *_: (None, None), direction=lambda *_, **__: None),
    )
    trail.local = lambda goal: trail.pose.to(Pose(*goal))
    plan = SideApproach(trail, (2.0, 0.0))
    assert plan.next(trail, 0.55)[1] == "inspect_side"
    trail.pose = Pose(yaw=1.38)
    assert plan.next(trail, 0.55)[1] == "inspect_other_side"
    trail.pose = Pose(yaw=-1.38)
    assert plan.next(trail, 0.55) is None


@pytest.mark.parametrize("answer", ["wrong_key", "redirect", "replay", "correct"])
def test_instance_preflight_only_sends_a_nonce(tmp_path, answer):
    key = secrets.token_hex(32)
    (tmp_path / "console.key").write_text(key)

    def respond(req):
        assert req.method == "GET" and req.url.path == "/v1/health"
        assert key not in str(req.headers) and not req.content
        nonce = req.headers["X-Duplex-Challenge"]
        if answer == "replay":
            nonce = "a" * 48
        proof = instance_proof((key if answer != "wrong_key" else "wrong").encode(), nonce)
        return httpx.Response(
            307 if answer == "redirect" else 401, headers={"x-duplex-proof": proof, "location": "/other"}
        )

    async def run():
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:1234/v1/", transport=httpx.MockTransport(respond)
        ) as c:
            if answer == "correct":
                assert await verify_instance(c, tmp_path) == key
            else:
                with pytest.raises(RuntimeError):
                    await verify_instance(c, tmp_path)

    asyncio.run(run())
