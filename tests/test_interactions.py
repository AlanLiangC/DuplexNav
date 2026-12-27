from evaluation.interactions import align, per_turn


def item(kind, seq, version=1, **payload):
    return {
        "kind": kind,
        "seq": seq,
        "goal_version": version,
        "session_id": "session",
        "sim_time_s": seq * 0.2,
        "wall_monotonic_ns": seq * 1_000_000,
        "payload": payload,
    }


PLAN = [
    {
        "command": {"event_id": "requested", "text": "停一下"},
        "expect": "hold",
        "after_action": 1,
        "offset_ms": 25,
    }
]
TRACE = {
    "client_events": [
        dict(kind="clip.start", name="requested", frame=12, after=1, sha256="ab"),
        dict(kind="clip.end", name="requested", frame=26),
    ]
}


def test_asr_join_uses_pcm_offsets_even_for_wrong_intent():
    audio = [
        item("user.text", 2, span=1, from_ms=100, text="停一下"),
        item("speech.begin", 3, span=2),
        item("speech.end", 6, span=2),
        item("user.text", 8, span=2, from_ms=864, text="先别停"),
        item("voice.dispatched", 9, span=2, event_id="recognized"),
    ]
    matched = align(PLAN, TRACE, audio)["requested"]
    assert matched["recognized"] == "先别停"
    assert matched["vad_onset_to_dispatch_ms"] == 6
    events = [
        item("action.submitted", 1),
        item("command.received", 11, event_id="recognized", received_ns=10_000_000),
        item("command.accepted", 12, event_id="recognized", intent="ack"),
    ]
    result = per_turn(PLAN[0], events, audio, matched, trace=TRACE)
    assert not result["correct"] and not result["applied"] and not result["missing"]
    audio.append(item("user.text", 13, span=3, from_ms=1500, text="停一下"))
    ambiguous = align(PLAN, TRACE, audio)["requested"]
    assert ambiguous["captured_spans"] == 2 and "event_id" not in ambiguous
    assert per_turn(PLAN[0], events, audio, ambiguous, trace=TRACE)["missing"]


def test_held_after_new_version_cannot_count_as_pause():
    events = [
        item("action.submitted", 1),
        item("command.received", 2, event_id="requested", received_ns=1_500_000),
        item("motion.hold_requested", 3, 2, residual=True),
        item("command.accepted", 4, 2, event_id="requested", intent="hold"),
        item("motion.held", 5, 3),
    ]
    stale = per_turn(PLAN[0], events, [], {}, trace=None)
    assert stale["correct"] and stale["triggered_hold"] and not stale["applied"]
    events[-1]["goal_version"] = 2
    valid = per_turn(PLAN[0], events, [], {}, trace=None)
    assert valid["applied"] and valid["hold_ms"] == 3.5 and valid["active_action_count"] == 1
