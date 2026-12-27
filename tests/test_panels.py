import pytest

from evaluation.spatial import panel, partition


def test_sampling_and_scene_partition_are_reproducible():
    cfg = dict(
        development_scenes=["A", "B"],
        comparison_scenes=["C"],
        pilot=[1],
        screen_seed=42,
        screen_counts={"single": 1, "multi": 1},
        screen=[2, 3],
    )
    selected = [
        dict(number=i, scene=scene, family=f)
        for i, (scene, f) in enumerate(
            [("A", "single"), ("A", "single"), ("B", "multi"), ("C", "multi")], 1
        )
    ]
    result = partition(cfg, selected)
    assert result["screen"] == {2, 3}
    assert result["comparison"] == {4}
    assert result["development"] == {1, 2, 3}
    for patch in [
        dict(comparison_scenes=["A", "C"]),
        dict(comparison_scenes=["D"]),
        dict(screen=[1, 3]),
        dict(pilot=[4]),
    ]:
        with pytest.raises(ValueError):
            partition({**cfg, **patch}, selected)
    with pytest.raises(ValueError):
        partition(cfg, selected + [selected[0]])


def test_only_paired_scores_contribute():
    def row(n, success):
        return dict(
            number=n,
            scene="a",
            family="single",
            instruction="go",
            sdk_id=str(n),
            success=success,
            status="completed",
            possible=1,
            earned=success,
            reason="stop",
            replay_match=True,
        )

    ref = {i: row(i, 0) for i in [1, 2, 3]}
    active = {i: row(i, 1) for i in [1, 2, 3]}
    active[1]["success"] = None
    delta = panel(ref, active, {1, 2}, 42)
    assert delta["paired"]["scored_pairs"] == 1 and delta["paired"]["delta_sr"] == 1
    assert delta["candidate"]["selected"] == 2 and delta["candidate"]["scored"] == 1
    assert delta["paired"]["delta_sr_ci95"] is None
    active[2]["instruction"] = "go left"
    with pytest.raises(ValueError, match="instructions"):
        panel(ref, active, {1, 2}, 42)
