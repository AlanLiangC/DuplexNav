"""Confirm exactly one opening command in the lab, before acquiring any ticket."""

import json

import pytest
from pydantic import ValidationError

from adapters.xvi.duplex_policy import DuplexPolicy
from contracts.messages import Command, Mode, RunSpec
from memory.journal import Journal


def spec(kind, mode="duplex_lab", **kw):
    return RunSpec(
        mode=mode,
        policy_profile="grid" if mode == "oracle_debug" else "duplex",
        episode_ids=[1],
        opening=Command(kind=kind, text="去窗边", **kw),
    )


@pytest.mark.parametrize("mode", ["home10_eval", "oracle_debug"])
def test_no_opening_in_other_modes(mode):
    with pytest.raises(ValidationError):
        spec("replace", mode)
    with pytest.raises(ValueError):
        DuplexPolicy(mode=mode, opening=Command(kind="replace", text="去窗边"))
    # Preserve published manifests and SDK inputs.
    item = RunSpec(
        mode=mode, policy_profile="grid" if mode == "oracle_debug" else "duplex", episode_ids=[1]
    )
    assert "opening" not in item.model_dump(mode="json")


@pytest.mark.parametrize("kind", ["cancel", "ack", "end", "point", "resume", "text"])
def test_only_confirmable_kinds_and_fresh_ids_allowed(kind):
    with pytest.raises(ValidationError):
        spec(kind, point=(1, 2) if kind == "point" else None)


def test_opening_cannot_borrow_previous_authority():
    for kw in ({"goal_version": 1}, {"epoch": 2}):
        with pytest.raises(ValidationError):
            spec("replace", **kw)
    item = spec("hold")
    with pytest.raises(ValidationError):
        RunSpec.model_validate(
            dict(item.model_dump(), interventions=[dict(after_action=1, command=item.opening)])
        )


def observe(step):
    return dict(step_id=step, observation_id=f"obs-{step}")


@pytest.mark.parametrize("kind", ["query", "replace", "append", "interrupt", "hold"])
def test_initial_frame_before_opening_and_no_duplicate(tmp_path, frame, kind):
    text = "你还记得我们从哪儿出发吗？" if kind == "query" else "去窗边"
    opening = Command(kind=kind, text=text)
    original = "Go to a chair."
    p = DuplexPolicy(mode=Mode.LAB, opening=opening, observer="off")
    p.decode_rgb_bytes = lambda obs: frame(obs["step_id"]).jpeg
    journal = Journal("initial", 1, tmp_path)
    try:
        p.reset({"instruction": original}, journal=journal)
        r = p.runtime
        assert not r.dialogue
        p._observe(observe(0), True)
        assert r.memory.home.observation_id == "obs-0"
        assert r.submitted == 0
        assert r.active.goal == (text if kind in ("replace", "interrupt") else original)
        assert len(r.stack) == int(kind == "interrupt")
        assert len(r.queue) == int(kind == "append")
        assert (r.state == "HELD") == (kind == "hold")
        if kind == "query":
            assert "起点" in r.receipts[opening.event_id]["text"]
        p._observe(observe(5), True)
        assert [
            e.kind
            for e in journal.events
            if e.kind in ("observation.decision", "command.accepted", "action.submitted")
        ] == ["observation.decision", "command.accepted", "observation.decision"]
        assert r.dialogue[0]["source"] == "opening"
    finally:
        p.close()


def test_loading_lease_pause_overrides_initial_replace(tmp_path, frame):
    p = DuplexPolicy(mode=Mode.LAB, opening=spec("replace").opening, observer="off")
    p.decode_rgb_bytes = lambda obs: frame(0).jpeg
    try:
        p.reset({"instruction": "Go straight."}, journal=Journal("pause", 1, tmp_path))
        (tmp_path / "commands.jsonl").write_text(
            json.dumps({"command": {"kind": "hold"}, "source": "lease"}) + "\n"
        )
        p._observe(observe(0), True)
        assert p.runtime.state == "HELD"
        assert p.runtime.active.goal == "去窗边"
        assert not p.runtime.ticket()
        assert [r["intent"] for r in p.runtime.receipts.values()] == ["replace", "hold"]
    finally:
        p.close()
