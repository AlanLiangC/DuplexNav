"""The experimental stop controls must be incapable of changing lab authority."""

import pytest
from pydantic import ValidationError

from adapters.xvi.duplex_policy import DuplexPolicy
from contracts.messages import RunSpec
from evaluation.stopping import choose
from memory.journal import Journal
from nav.lightnav import Prediction
from tests.test_observer import Replies

INSTRUCTION = "First go to the white bed. Then go to the blue vase."


@pytest.mark.parametrize(
    "mode,profile",
    [
        ("duplex_lab", "duplex"),
        ("home10_eval", "duplex_spatial"),
        ("home10_eval", "lightnav"),
        ("oracle_debug", "grid"),
    ],
)
def test_cannot_override_a_different_method(mode, profile):
    with pytest.raises(ValidationError):
        RunSpec(mode=mode, episode_ids=[1], policy_profile=profile, stop_rule="direct")


@pytest.mark.parametrize("rule", ["direct", "staged", "verified"])
def test_stop_gate_and_stage_effect(rule, frame):
    p = DuplexPolicy(profile="duplex", observer="off", stop_rule=rule)
    journal = Journal("test", 1)
    try:
        p.reset({"instruction": INSTRUCTION}, journal=journal)
        r = p.runtime
        r.observe(frame(0), decision=True)
        ticket = r.ticket()
        command = p._goal_text(ticket)
        assert (command == INSTRUCTION) == (rule == "direct")
        assert len(r.active.stages) == (1 if rule == "direct" else 2)
        pred = Prediction(True, ((0, 0, 0),), 1, 1, visible=False)
        p._predict = lambda frame, ticket: pred
        calls = Replies("no")
        p.vision.inspect = calls.inspect
        p.nav.instruction = command
        action, reason = p._decide(ticket, r.boundary)
        assert len(calls.calls) == int(rule == "verified")
        submitted = []
        if rule == "verified":
            assert action != "STOP"
        else:
            assert action == "STOP"
            assert r.commit(ticket, action, submitted.append, evidence=reason) == (rule == "direct")
            if rule == "staged":
                assert not submitted and r.active.stage == 1
                assert not r.current(ticket)
            else:
                assert submitted == ["STOP"] and r.state == "STOPPING"
    finally:
        p.close()


def test_panel_has_no_filter_for_stages_or_outcome():
    cfg = dict(release="X", families=dict(multi=2), rules=dict(direct="", staged="", verified=""))
    records = [
        dict(number=1, family="multi"),
        dict(number=2, family="single"),
        dict(number=3, family="multi"),
    ]
    assert choose(cfg, dict(release="X", episodes=records)) == [1, 3]
    with pytest.raises(ValueError):
        choose(cfg, dict(release="X", episodes=records[:-1]))
    with pytest.raises(ValueError):
        choose(cfg, dict(release="X", episodes=[records[0], records[0]]))


def test_pointing_state_does_not_count_as_decoded_or_submitted_stop(tmp_path, monkeypatch):
    from evaluation.stopping import inspect_trial

    journal = [
        dict(kind="policy.ready", payload=dict(stop_rule="direct")),
        dict(kind="nav.connected", payload=dict(instruction=INSTRUCTION)),
        dict(kind="nav.prediction", payload=dict(stop=False, pointing=dict(apos_state="stop"))),
        dict(kind="nav.prediction", payload=dict(stop=False, pointing=dict(apos_state="stop"))),
        dict(kind="nav.prediction", payload=dict(stop=False, pointing=None)),
        dict(kind="action.submitted", payload=dict(action={"kind": "path"})),
    ]
    monkeypatch.setattr("evaluation.stopping.read_events", lambda p: iter(journal))
    result = inspect_trial(
        tmp_path, "direct", INSTRUCTION, dict(status="completed", success=0, reason="stall_timeout")
    )
    assert result["pointing_only"] == 2 and result["any_pointing_only"] == 1
    assert result["decoded"] == result["sdk_stops"] == result["stopped_failed"] == 0
    assert result["stalls"] == 1
    journal.extend(
        [
            dict(kind="nav.prediction", payload=dict(stop=True, pointing=dict(apos_state="stop"))),
            dict(kind="stage.stop_candidate", payload={}),
            dict(kind="action.submitted", payload=dict(action="STOP")),
        ]
    )
    result = inspect_trial(tmp_path, "direct", INSTRUCTION, dict(status="completed", success=0))
    assert result["decoded"] == result["sdk_stops"] == result["stopped_failed"] == 1
    assert result["pointing_only"] == 2
