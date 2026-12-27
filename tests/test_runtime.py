import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest
from pydantic import ValidationError

from brain.intents import classify, plan_stages
from contracts.messages import Command, RunSpec
from memory.journal import Journal
from runtime.reducer import Runtime


@pytest.mark.parametrize(
    "text,expected",
    [
        ("你还记得我们从哪儿出发吗？", "query"),
        ("顺便留意一下门边的开关。", "monitor"),
        ("等一下，先回门口。", "interrupt"),
        ("继续刚才的任务。", "resume"),
        ("先别停", "ack"),
        ("不要停下来。", "ack"),
        ("停一下", "hold"),
        ("嗯继续", "resume"),
        ("不是，回去", "hold"),
        ("现在要去哪儿", "query"),
        ("等一下", "hold"),
        ("完成后回到起点", "append"),
        ("我说先去床边，不对，改去卫生间", "replace"),
        ("你为什么停下了？", "query"),
        ("别走了", "hold"),
        ("不要继续", "hold"),
        ("取消当前任务", "cancel"),
        ("结束本局", "end"),
        ("啊，不对，先停一下。", "hold"),
        ("不要改去厨房。", "ack"),
        ("顺便告诉我有没有红色椅子。", "monitor"),
        ("嗯，谢谢。", "ack"),
        ("别动，请你先别动。", "hold"),
        ("嗯，嗯，知道了。", "ack"),
        ("请你继续导航。", "resume"),
        ("完成这个任务之后去厨房。", "append"),
    ],
)
def test_intent(text, expected):
    assert classify(Command(text=text)).intent == expected


def test_read_only_turns_and_retransmission(runtime):
    r = runtime
    before = r.ticket()
    for k, text in enumerate(["还记得起点吗？", "嗯", "先别停", "顺便留意门口的开关", "完成后回到起点"]):
        event = Command(text=text, event_id=f"cmd-{k}")
        receipt = r.command(event)
        assert r.command(event) == receipt
        assert r.ticket() == before
    assert len(r.queue) == 1 and len(r.monitors) == 1
    assert r.dialogue_revision == 5


def test_abandoning_search_does_not_complete_a_stage_or_run_queued_goal(runtime):
    original = runtime.ticket()
    runtime.command(Command(text="完成后回到起点"))
    assert len(runtime.queue) == 1
    sent = []
    assert runtime.commit(original, "STOP", sent.append, evidence="search_exhausted")
    assert runtime.active.stage == 0 and runtime.active.id == original.task_id
    assert not runtime.active.evidence and sent == ["STOP"]
    assert runtime.state == "STOPPING" and len(runtime.queue) == 1


def test_coverage_without_scene_suffix_is_split_by_description():
    stages = plan_stages(
        "Find every cabinet in a bedroom, and every vase in a corridor. "
        "Approach every matching object in any order, then stop beside the last one."
    )
    assert len(stages) == 2
    assert "cabinet in a bedroom" in stages[0] and "vase in a corridor" in stages[1]
    assert all("Approach every" not in stage for stage in stages)


def test_stage_and_resume(runtime, frame):
    r = runtime
    assert not r.commit(r.ticket(), "STOP", pytest.fail)
    assert r.active.stage == 1
    r.observe(frame(50), decision=True)
    old = r.ticket()
    r.command(Command(text="等一下，先回门口"))
    assert r.stack[-1].resume_anchor == "obs-50"
    assert not r.commit(old, "STOP", pytest.fail)
    r.observe(frame(90, (80, 180, 80)), decision=True)
    r.command(Command(text="继续刚才的任务。"))
    assert r.active.stage == 1 and r.active.relocation == "relocalize"
    assert r.memory.home.observation_id == "obs-0"
    assert r.active.resume_anchor == "obs-50"
    assert r.commit(r.ticket(), "STOP", lambda action: {})
    assert r.ticket() is None


def test_cancel_and_end_are_distinct(runtime):
    r = runtime
    r.command(Command(kind="interrupt", text="thermostat"))
    r.command(Command(kind="cancel"))
    assert r.active.instruction.startswith("Go to a bed")
    r.command(Command(kind="cancel"))
    assert r.state == "IDLE" and r.ticket() is None
    r.command(Command(kind="replace", text="new room"))
    assert r.ticket().instruction == "new room"
    r.command(Command(kind="end"))
    assert not r.command(Command(kind="resume"))["accepted"]
    assert r.state == "ENDING"


def test_commit_is_atomic_and_hold_waits_for_ack(runtime, frame):
    r = runtime
    entered, release = Event(), Event()

    def dispatch(action):
        entered.set()
        assert release.wait(2)
        return {"action_id": "physical-1"}

    old = r.ticket()
    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(r.commit, old, {"move": 0.4}, dispatch)
        assert entered.wait(2)
        pending = pool.submit(r.command, Command(kind="hold"))
        time.sleep(0.02)
        assert not pending.done()
        release.set()
        assert future.result()
        assert pending.result()["state"] == "HOLD_PENDING"
    assert r.ticket() is None and not r.commit(old, "STOP", pytest.fail)
    r.observe(frame(5), decision=False)
    assert r.state == "HOLD_PENDING"
    r.observe(frame(15), decision=True, feedback="completed")
    assert r.state == "HELD"
    r.command(Command(kind="resume"))
    assert r.ticket().instruction == old.instruction
    assert r.ticket().source_observation_id == "obs-15"
    assert r.ticket().session_id == old.session_id


def test_stale_futures_and_wrong_epoch(runtime, frame):
    r = runtime
    t = r.ticket()
    for field, value in (
        ("episode_epoch", 2),
        ("goal_version", 2),
        ("session_id", "old"),
        ("source_observation_id", "wrong"),
        ("task_id", "wrong"),
    ):
        assert not r.commit(replace(t, **{field: value}), {}, pytest.fail)
    assert not r.command(Command(kind="end", epoch=5))["accepted"]
    r.command(Command(kind="replace", text="go to the sink"))
    assert not r.commit(t, "STOP", pytest.fail)
    new = Runtime(t.instruction, Journal("test", 2))
    new.observe(frame(0), decision=True)
    assert not new.commit(t, {}, pytest.fail)
    assert not new.memory.entities and not new.dialogue and not new.stack


def test_race_many_replacements(runtime):
    r = runtime
    calls = []
    for i in range(100):
        outdated = r.ticket()
        r.command(Command(kind="replace", text=f"room {i}"))
        assert not r.commit(outdated, {}, calls.append)
    assert calls == []
    assert sum(e.kind == "action.discarded" for e in r.journal.events) == 100


def test_protocol_separation():
    data = dict(episode_ids=[1], policy_profile="lightnav", mode="home10_eval")
    assert RunSpec(**data)
    for override in (
        dict(mode="oracle_debug"),
        dict(policy_profile="grid"),
        dict(episode_ids=[1, 1]),
        dict(protocol="v0"),
        dict(arbitrary_command="ls"),
        dict(interventions=[{"after_action": 1, "command": {"kind": "hold"}}]),
    ):
        with pytest.raises(ValidationError):
            RunSpec(**{**data, **override})


def test_full_route_preserved():
    route = "Leave the bathroom past the sink. Turn left before the sofa, then right. Stop at a blue towel."
    assert plan_stages(route) == (route,)
