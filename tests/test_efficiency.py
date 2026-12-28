from datetime import datetime

import pytest

from scripts.efficiency import decision_times, distribution, records, worker_seconds


def test_worker_clock_keeps_same_attempt_export(tmp_path):
    log = tmp_path / "worker-0.log"
    log.write_text(
        "2026-12-27T03:00:02+00:00 start 29 GPU 3 attempt 0001\n"
        "Traceback from the executor\n"
        "2026-12-27T03:00:08.250+00:00 29 unscored None PolicyError\n"
    )
    begin, end = map(datetime.fromisoformat, ("2026-12-27T03:00Z", "2026-12-27T03:01Z"))
    recovery = tmp_path / "episodes/0029/attempts/0001/recovery.json"
    recovery.parent.mkdir(parents=True)
    recovery.write_text('{"same_attempt": true}')
    assert worker_seconds(tmp_path, [3], begin, end) == {29: 6.25}
    recovery.write_text('{"same_attempt": false}')
    with pytest.raises(ValueError, match="new attempt"):
        worker_seconds(tmp_path, [3], begin, end)


def test_worker_clock_rejects_missing_or_wrong_end(tmp_path):
    log = tmp_path / "worker-0.log"
    begin, end = map(datetime.fromisoformat, ("2026-12-27T03:00Z", "2026-12-27T03:01Z"))
    start = "2026-12-27T03:00:02+00:00 start 1 GPU 0 attempt 0001\n"
    log.write_text(start)
    with pytest.raises(ValueError, match="missing end"):
        worker_seconds(tmp_path, [0], begin, end)
    log.write_text(start + "2026-12-27T03:00:08+00:00 2 completed 1\n")
    with pytest.raises(ValueError, match="bad end"):
        worker_seconds(tmp_path, [0], begin, end)


def test_sync_checks_exclude_background_vision_and_execution_receipts():
    decisions = [
        {"frame_step": 0, "policy_s": 0.25},
        {"inference": "a", "status": "completed"},
        {"frame_step": 5, "policy_s": 4.25},
    ]
    events = [
        {"kind": "observation.decision", "step_id": 0},
        {"kind": "vision.result", "step_id": 0, "payload": {"tool": "scene"}},
        {"kind": "observation.decision", "step_id": 5},
        {"kind": "vision.result", "step_id": 5, "payload": {"tool": "stop"}},
        {"kind": "vision.result", "step_id": 5, "payload": {"tool": "floor"}},
    ]
    pairs = decision_times(decisions, events)
    assert pairs == [(250, 0), (4250, 2)]
    assert distribution([ms for ms, _ in pairs])["p95"] == 4050
    with pytest.raises(ValueError, match="decision mismatch"):
        decision_times(decisions, events[1:])
    events[-1]["step_id"] = 6
    with pytest.raises(ValueError, match="unmatched synchronous"):
        decision_times(decisions, events)


def test_edited_timing_file_rejected_before_aggregation(tmp_path):
    (tmp_path / "events.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="changed"):
        records(tmp_path, "events.jsonl", {"events.jsonl_sha256": "0" * 64})
