from threading import Event
from types import SimpleNamespace

import pytest

from brain.observer import Observer
from brain.vision import Evidence
from contracts.messages import Command
from memory.journal import Journal
from nav.lightnav import Prediction
from nav.supervisor import Supervisor
from runtime.reducer import Runtime


class Replies:
    """Control completion order independently of the reducer thread."""

    def __init__(self, *verdicts, delayed=False):
        self.wait = Event()
        self.started = Event()
        self.calls = []
        self.verdicts = iter(verdicts)
        if not delayed:
            self.wait.set()

    def inspect(self, question, frames, *, english=False):
        self.calls.append((question, frames))
        self.started.set()
        assert self.wait.wait(3)
        value = next(self.verdicts)
        return Evidence(
            "可见一只开关。",
            value,
            0.91,
            tuple(f.observation_id for f in frames),
            frames[-1].sim_time_s,
            50,
        )


def test_active_observer_has_one_pending_call_and_never_changes_authority(runtime, frame):
    r = runtime
    r.command(Command(text="顺便留意门边的开关"))
    vision = Replies("yes", "yes", delayed=True)
    o = Observer(r, vision, "hybrid")
    try:
        original = r.ticket()
        o.consider()
        assert vision.started.wait(2)
        for _ in range(4):
            o.consider()
        assert len(vision.calls) == 1
        vision.wait.set()
        o._pending.result(2)
        assert r.ticket() == original
        assert not list(r.monitors.values())[0].reported
        r.observe(frame(55), decision=False)
        o.consider()
        assert not list(r.monitors.values())[0].reported
        assert len(vision.calls) == 1
        r.observe(frame(110, color=(110, 75, 0)), decision=False)
        o.consider()
        o._pending.result(2)
        assert list(r.monitors.values())[0].reported
        assert r.dialogue[-1]["evidence_ids"] == ["obs-0", "obs-110"]
        assert len([e for e in r.journal.events if e.kind == "monitor.reported"]) == 1
        assert r.ticket() == original
        o.consider()
        assert len(vision.calls) == 2
    finally:
        vision.wait.set()
        o.close()


@pytest.mark.parametrize("branch", ["ask", "background"])
def test_late_tool_results_cannot_modify_new_goal(runtime, branch):
    vision = Replies("yes", delayed=True)
    o = Observer(runtime, vision, "hybrid")
    try:
        if branch == "ask":
            o.ask("画面里看到了什么？", runtime.dialogue_revision)
        else:
            o.consider()
        assert vision.started.wait(2)
        runtime.command(Command(text="改去厨房"))
        current = runtime.ticket()
        spoken = list(runtime.dialogue)
        vision.wait.set()
        for pool in [o.interactive, o.background]:
            pool.shutdown(wait=True)
        result = [e for e in runtime.journal.events if e.kind == "vision.result"]
        assert len(result) == 1 and result[0].payload["stale"]
        assert runtime.ticket() == current
        assert runtime.dialogue == spoken
        assert not runtime.memory.entities
    finally:
        vision.wait.set()
        o.close()


def test_same_instance_needs_independent_evidence(frame):
    r = Runtime("Find every red chair in this scene. Stop by the last one.", Journal("cover", 2))
    r.observe(frame(0), decision=True)
    key = f"instance-{r.active.id}-0"
    vision = Replies("yes", "yes", "unknown", "yes", "yes")
    o = Observer(r, vision, "hybrid")
    try:
        o.consider()
        o._pending.result(2)
        assert len(r.sightings[key]) == 1
        for step, expected in [(650, 1), (1300, 2)]:
            r.observe(frame(step, (step // 10, 4, 200)), decision=False)
            o.consider()
            o._pending.result(2)
            assert len(r.sightings[key]) == expected
        r.record_sighting(key, r.memory.latest, 0.9, "near", near=True)
        assert len(r.sightings[key]) == 2
        assert r.memory.entities[r.sightings[key][-1]]["near"]
        assert sum(e.payload["novel"] for e in r.journal.events if e.kind == "instance.observed") == 2
    finally:
        o.close()


def test_candidate_needs_two_votes_and_visual_check(runtime):
    r = runtime
    vision = Replies("yes", "no")
    policy = SimpleNamespace(
        runtime=r, vision=vision, arc_limit=0.55, nav=SimpleNamespace(instruction="Find the bed.")
    )
    sup = Supervisor()
    ticket = r.ticket()
    sup.start(ticket)
    pred = Prediction(False, ((0, 0, 0.1),), 1, 1, visible=True, pointing={"apos_state": "stop"})
    action, _ = sup.decide(policy, ticket, r.boundary, pred)
    assert action != "STOP" and not vision.calls
    action, reason = sup.decide(policy, ticket, r.boundary, pred)
    assert action == "STOP" and reason == "verified_stationary_intent"
    assert len(vision.calls) == 2


def test_outdated_confirmation_cannot_produce_stop(runtime):
    r = runtime
    ticket = r.ticket()

    def replace(question, frames):
        r.command(Command(text="停一下"))
        return Evidence("yes", "yes", 0.98, ("obs-0",), 0, 2)

    policy = SimpleNamespace(
        runtime=r,
        vision=SimpleNamespace(inspect=replace),
        arc_limit=0.55,
        nav=SimpleNamespace(instruction="Find the bed."),
    )
    sup = Supervisor()
    sup.start(ticket)
    pred = Prediction(True, ((0, 0, 0.01),), 1, 1, visible=True)
    action, reason = sup.decide(policy, ticket, r.boundary, pred)
    assert action is None and reason == "expired"
    assert r.state == "HELD"
    assert not r.commit(ticket, action, pytest.fail)
    assert r.journal.events[-1].kind == "action.discarded"


def test_slow_initial_result_can_use_corroborating_progress_without_queue(runtime, frame):
    r = runtime
    r.command(Command(text="顺便留意一下门边的开关"))
    vision = Replies("yes", "yes", delayed=True)
    watcher = Observer(r, vision, "hybrid")
    try:
        watcher.consider()
        assert vision.started.wait(2)
        for i in range(5, 211, 5):
            r.observe(frame(i, (i, i // 2, 45)), decision=False)
            watcher.consider()
        assert len(vision.calls) == 1
        vision.wait.set()
        watcher._pending.result(2)
        watcher.consider()
        watcher._pending.result(2)
        [m] = r.monitors.values()
        assert m.reported and m.observations == ["obs-0", "obs-75"]
        assert [x.step_id for x in vision.calls[1][1]] == [0, 75]
        assert m.reported_at == pytest.approx(1.5)
        assert r.memory.latest.step_id == 210 and len(vision.calls) == 2
        assert len([e for e in r.journal.events if e.kind == "monitor.reported"]) == 1
    finally:
        vision.wait.set()
        watcher.close()


def test_watch_does_not_mix_stages_or_reprocess_same_candidate(runtime, frame):
    r = runtime
    r.command(Command(text="顺便留意门边的开关"))
    vision = Replies("yes", "no", "yes", "yes")
    watcher = Observer(r, vision, "hybrid")
    try:
        for i, color in [(0, None), (70, (255, 80, 60)), (160, (65, 255, 88)), (240, (110, 22, 220))]:
            if i:
                r.observe(frame(i, color), decision=True)
            if i == 160:
                r.active.stage = 1
            watcher.consider()
            watcher._pending.result(2)
        [m] = r.monitors.values()
        assert m.reported and m.reported_stage == 1
        assert m.observations == ["obs-160", "obs-240"]
        assert [[x.step_id for x in pics] for _, pics in vision.calls] == [
            [0],
            [0, 70],
            [160],
            [160, 240],
        ]
    finally:
        watcher.close()
