from dataclasses import asdict

import pytest

from contracts.messages import Command
from evaluation.compare import paired
from evaluation.reports import interaction, progress, rates
from nav.xvi_action import turn


def test_stage_and_coverage_have_different_fields():
    assert progress(dict(completed_stages=0, total_stages=2)) == {
        "official_visits": 0,
        "required": 2,
        "last_visit_s": None,
    }
    assert progress(
        dict(visited_count=2, required_count=4, visits=[{"timestamp_s": 1}, {"timestamp_s": 5}])
    ) == {"official_visits": 2, "required": 4, "last_visit_s": 5}


def data(n, success):
    return dict(
        number=n,
        sdk_id=f"x-{n}",
        scene="S1" if n % 2 else "S2",
        family="single",
        success=success,
        earned=success,
        possible=1,
        status="completed" if success is not None else "unscored",
    )


def test_paired_handles_missing_scores_reordered_records_and_nonindependence():
    a = [data(1, 1), data(2, 0), data(3, 0), data(4, None)]
    b = [data(2, 1), data(3, 1), data(4, 1), data(1, 0), data(5, 1)]
    assert rates(a)["scored"] == 3
    result = paired(a, b)
    assert result["scored_pairs"] == 3 and result["shared"] == 4 and result["clusters"] == 2
    assert result["delta_sr"] == pytest.approx(1 / 3)
    assert result["delta_sr_ci95"] == [0, 1]
    assert result["gained"] == 2 and result["lost"] == 1
    assert paired(a, [data(3, 0)])["delta_sr_ci95"] is None
    assert paired(a, [])["delta_sr"] is None
    with pytest.raises(ValueError, match="duplicate"):
        paired(a + a, b)
    with pytest.raises(ValueError, match="identity"):
        paired(a, [{**data(1, 1), "sdk_id": "another"}])


def events(runtime):
    return [e.model_dump() for e in runtime.journal.events]


def test_stale_denominator_and_already_accepted_action_are_separate(runtime, frame):
    r = runtime
    action = turn(0.2)
    assert r.commit(r.ticket(), action, lambda _: None)
    r.command(Command(kind="hold"))
    r.observe(frame(25), decision=True)
    assert r.state == "HELD"
    a = interaction(events(r), [], {})
    assert a["residual_actions"] == 1 and a["stale_submission_rate"] is None
    r.command(Command(kind="resume"))
    old = r.ticket()
    r.command(Command(text="改去厨房"))
    assert not r.commit(old, action, pytest.fail)
    a = interaction(events(r), [], {})
    assert a["stale_candidates"] == 1 and a["stale_submission_rate"] == 0
    # A malformed submission in an offline audit must be counted, even if
    # no discard event exists for it.
    r.emit("action.submitted", ticket=asdict(old), source=old.source_observation_id)
    assert interaction(events(r), [], {})["stale_submissions"] == 1


def test_visual_claim_denominators_and_recovery(runtime):
    cmd = Command(text="顺便留意门边开关")
    runtime.command(cmd)
    protocol = [
        dict(command=cmd.model_dump(), expect="monitor"),
        dict(command={"event_id": "never"}, expect="resume"),
    ]
    row = interaction(events(runtime), protocol, {"success": 1})
    assert row["visual_replies"] == 0 and row["unsupported_visual_replies"] == 0
    assert row["recovery_requested"] == 1 and row["original_goal_success_after_resume"] == 0
    runtime.emit("monitor.reported", frames=["screen"])
    runtime.say("当前画面无法确认。", cause="vision")
    runtime.say("左边有门。", cause="vision")
    row = interaction(events(runtime), protocol, {})
    assert row["visual_abstentions"] == 1 and row["monitor_reports"] == 1
    assert row["unsupported_visual_replies"] == 1 and row["visual_replies"] == 3
