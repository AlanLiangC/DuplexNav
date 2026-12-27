import json
from pathlib import Path

import pytest

from brain.intents import classify, plan_stages
from contracts.messages import Command
from nav.supervisor import is_return

CHALLENGE = json.loads(Path("configs/voice-challenge.json").read_text())["utterances"]


@pytest.mark.parametrize("text,label", CHALLENGE.values(), ids=list(CHALLENGE))
def test_mandarin_decisions(text, label):
    assert classify(Command(text=text)).intent == label


@pytest.mark.parametrize(
    "text,goal",
    [
        ("等你到了那里，再回到出发的位置。", "回到出发的位置"),
        ("不去客厅了，改厨房。", "厨房"),
        ("临时到阳台看看，然后再继续原任务。", "到阳台看看"),
        ("不是去卫生间，不对，改去起居室。", "起居室"),
        ("现在去客厅，不对改到厨房。", "厨房"),
    ],
)
def test_goal_after_temporal_and_correction_markers(text, goal):
    assert classify(Command(text=text)).text == goal


def test_separate_return_goals_from_directions():
    stages = plan_stages("去餐桌边，然后去冰箱，之后再回到出发的位置。")
    assert stages == ("去餐桌边", "去冰箱", "回到出发的位置。")
    assert [is_return(stage) for stage in stages] == [False, False, True]
    for variant in ("返回起点", "回到最初的起点", "回到我们出发的地方", "返回原来的出发点"):
        assert is_return(variant)
    for route in ("先左转再去卧室", "路过冰箱然后去门口", "沿沙发走到尽头，右转再去厨房"):
        assert plan_stages(route) == (route,)


def test_explicit_type_is_authoritative_and_quoted_speech_never_moves():
    for text in ["“继续走”", "你说过改去大门吗？", "我没有说先去厨房。", "Did you say stop?"]:
        assert classify(Command(text=text)).intent == "query"
    command = Command(kind="query", text="别动")
    assert classify(command).intent == "query"


def test_queue_return_keeps_original_goal_and_motion(runtime):
    before = runtime.ticket()
    runtime.command(Command(text=CHALLENGE["append-home"][0]))
    assert runtime.current(before)
    assert is_return(runtime.queue[-1].goal)
    runtime.command(Command(text=CHALLENGE["negative"][0]))
    assert runtime.current(before)
    runtime.command(Command(text=CHALLENGE["hold-later"][0]))
    assert not runtime.current(before)
    assert runtime.state == "HELD"


@pytest.mark.parametrize(
    "text",
    [
        "去电视机旁边停下",
        "去卧室，然后停下来。",
        "回到起点后停止",
        "Go to the door and stop.",
        "请停在客厅沙发旁边",
        "Stop next to the red cabinets.",
        "回到出发的位置，停在那里。",
    ],
)
def test_stopping_at_a_destination_is_not_an_immediate_pause(text):
    result = classify(Command(text=text))
    assert result.intent == "replace"
    assert result.text == text


@pytest.mark.parametrize(
    "text",
    [
        "现在就停下",
        "停在原地",
        "请停在这里",
        "去门口，不，停下",
        "Go to the door, actually, stop.",
        "往前走，不对，马上停下来",
        "Stop here",
        "去餐桌旁，立刻停止",
    ],
)
def test_an_explicit_halt_or_correction_does_not_start_a_new_task(text):
    assert classify(Command(text=text)).intent == "hold"


def test_punctuation_and_explicit_correction():
    assert classify(Command(text="完成当前的任务，以后再去找冰箱。")).intent == "append"
    assert classify(Command(text="先不要去卧室，改去客厅")).text == "客厅"
    assert classify(Command(text="去餐厅，不对，还是算了。")).intent == "cancel"
