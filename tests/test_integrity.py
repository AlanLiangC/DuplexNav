import pytest
from fastapi import HTTPException

from evaluation.archive import review_receipts
from evaluation.voice_audit import audit
from gateway.store import pair_statistics
from memory.journal import save


def test_final_rejection_and_reexport_are_distinct():
    action = {"kind": "path"}
    records = [dict(frame_step=0, actions=[action]), dict(frame_step=10, actions=[], stop=True)]
    log = [dict(seq=1, kind="action.submitted", payload=dict(action=action))]
    assert review_receipts(log, records) == (2, 1, 0)
    log.append(
        dict(seq=2, kind="action.rejected", payload=dict(reason="executor_already_finished", action="STOP"))
    )
    assert review_receipts(log, records) == (2, 1, 1)
    log[1]["payload"]["action"] = action
    with pytest.raises(ValueError):
        review_receipts(log, records)
    with pytest.raises(ValueError):
        review_receipts(log[:1], records[::-1])


def test_web_pairs_require_matching_identity_and_distinct_runs(tmp_path):
    def make(name, scores, mismatch=False, mode="home10_eval"):
        p = tmp_path / name
        p.mkdir()
        ids = [1, 2, 3]
        save(
            p / "manifest.json",
            dict(
                release="dev",
                dataset="sha",
                sdk="sdk",
                spec=dict(mode=mode, seed=42, episode_ids=ids),
                selection=[
                    dict(scene=str(i), number=i, sdk_id=str(i + int(mismatch)), family="single")
                    for i in ids
                ],
            ),
        )
        for n, x in enumerate(scores, 1):
            (p / "episodes" / f"{n:04d}").mkdir(parents=True)
            save(
                p / "episodes" / f"{n:04d}" / "summary.json",
                dict(success=x, earned=x, possible=1, status="completed"),
            )
        return p

    a = make("a", [1, 0, 1])
    b = make("b", [1, 1])
    result = pair_statistics(a, b)
    assert result["gained"] == 1 and result["delta_sr"] == 0.5
    assert result["shared"] == 3 and result["scored_pairs"] == 2 and result["clusters"] == 2
    assert result["delta_sr_ci95"] == [0, 1]
    for other in (a, make("c", [1, 1], True), make("d", [1], mode="oracle_debug")):
        with pytest.raises(HTTPException) as err:
            pair_statistics(a, other)
        assert err.value.status_code == 409


def test_soak_matches_span_before_or_after_next_turn(tmp_path):
    import json

    planned = [dict(name="hold", intent="hold", start_ms=t, end_ms=t + 500) for t in (1000, 4000)]
    save(tmp_path / "test.json", dict(seconds=10, planned=planned, frame_ms=80, pcm_hz=16000))
    events = [
        dict(ms=2200, kind="turn", span=1, from_ms=960, intent="hold"),
        dict(ms=4300, kind="audio.first", span=1),
        dict(ms=5100, kind="turn", span=2, from_ms=3936, intent="hold"),
        dict(ms=5150, kind="tool.held"),
    ]
    (tmp_path / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    summary, _, _ = audit(tmp_path)
    assert summary["matched_pcm"] == 1 and summary["before_next"] == 0
    assert summary["missed_pcm"] == [2] and summary["missed_with_hold"] == 1
