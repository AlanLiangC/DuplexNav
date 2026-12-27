from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from contracts.messages import Command, Intervention, RunSpec
from evaluation.visits import aggregate
from memory.journal import load
from nav.revisit import NEAR_M
from runtime.controls import Feed
from scripts.visit_trials import CONFIG, plans
from tests.test_reference import observe


def test_trials_have_controls_and_bound_trigger():
    cfg = load(CONFIG)
    assert cfg["review"]["max_distance_m"] == NEAR_M
    entries = list(plans(cfg))
    assert len(entries) == 14
    assert [i for arm, i, _ in entries if arm == "visit"] == [
        i for arm, i, _ in entries if arm == "monitor"
    ]
    for arm, _, spec in entries:
        assert spec.opening.kind == "monitor"
        if arm == "monitor":
            assert not spec.interventions
        else:
            [item] = spec.interventions
            assert item.when_reported
            assert item.command.text == "过去看看" and item.command.kind == "text"
    event = Intervention(after_action=1, command=Command(text="过去看看"))
    assert "when_reported" not in event.model_dump()
    with pytest.raises(ValidationError):
        RunSpec(
            mode="oracle_debug",
            policy_profile="grid",
            episode_ids=[1],
            interventions=[item],
        )


@pytest.mark.parametrize("replace", [True, False])
def test_timer_waits_for_report_and_binds_authority(runtime, frame, monkeypatch, replace):
    r = runtime
    cfg = next(s for arm, _, s in plans(load(CONFIG)) if arm == "visit")
    timer = SimpleNamespace(now=1_000_000_000)
    monkeypatch.setattr("runtime.controls.time.monotonic_ns", lambda: timer.now)
    watch = Feed(r, None, cfg.interventions, r.command)
    watch.poll()
    assert watch.waiting and not watch.triggered
    r.submitted = 1
    watch.poll()
    assert watch.waiting and not watch.triggered
    report = observe(r, frame)
    watch.poll()
    assert watch.triggered and not watch.waiting
    original = r.active.id
    if replace:
        r.command(Command(kind="replace", text="去柜子旁边"))
    timer.now += cfg.interventions[0].offset_ms * 1_000_000
    watch.poll()
    watch.poll()
    assert not watch.triggered
    receipt = r.receipts[cfg.interventions[0].command.event_id]
    if replace:
        assert not receipt["accepted"]
        assert not r.stack and r.active.goal == "去柜子旁边"
        assert not report.visited
    else:
        assert receipt["intent"] == "interrupt" and report.visited
        assert len(r.stack) == 1 and r.stack[0].id == original


def test_unreached_trigger_kept_in_denominator():
    stats = aggregate(
        [
            {"status": "completed", "confirmed": True, "stage_restored": True, "until_resume_ms": 500},
            {"status": "completed"},
            {"status": "pending"},
        ]
    )
    assert stats["selected"] == 3 and stats["confirmed"] == 1
    assert stats["resume_wall_ms_p50"] == 500
