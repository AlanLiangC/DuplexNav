"""PointNav using DuplexNav's session, memory, motion ticket and bounded trajectory."""

from __future__ import annotations

import io
import json
import math
import time
from dataclasses import asdict

import numpy as np

from nav.lightnav import Frame, Navigator, point_prompt
from nav.xvi_action import fit_prefix
from runtime.reducer import Runtime

# ABotN supplies discrete poses, not a physics clock. This is only the presentation time base.
REPLAY_FPS = 5


def frame_at(image, step: int) -> Frame:
    stream = io.BytesIO()
    image.convert("RGB").save(stream, "JPEG", quality=95)
    return Frame(f"rgb-{step}", step, step / REPLAY_FPS, stream.getvalue())


def waypoints(action, poi: bool):
    """PointGoal selects index 1 and PoiGoal index 2, unless an earlier sample reaches the goal."""
    if action == "STOP":
        poses = [(0.0, 0.0, 0.0)]
    elif action["kind"] == "primitive" and action["parameters"]["operation"] == "turn":
        poses = [(0.0, 0.0, math.radians(action["parameters"]["angle_deg"]))]
    else:
        poses = action["parameters"]["points"]
    # Keep intermediate arrival checks and the endpoint, all within the same bounded prefix.
    count = min(len(poses), 3 if poi else 2)
    if not count:
        raise ValueError("empty ABotN action")
    selected = [poses[math.ceil(i * len(poses) / count) - 1] for i in range(1, count + 1)]
    # Upstream get_pred_poses swaps and negates waypoints, but rotates directions as-is.
    return dict(
        waypoint=[[-y, x] for x, y, yaw in selected],
        directions=[[math.cos(yaw), math.sin(yaw)] for x, y, yaw in selected],
        arrive=action == "STOP",
    )


class PointPolicy:
    def __init__(self, journal, decisions, *, poi: bool, arc: float, navigator=None):
        self.nav = navigator or Navigator(camera="pinhole")
        self.journal = journal
        self.decisions = decisions
        self.poi = poi
        self.arc = arc
        self.runtime = None
        self.steps = 0

    def reset(self):
        if self.runtime is not None:
            raise RuntimeError("each ABotN task requires a fresh policy")
        self.runtime = Runtime(
            "Navigate to the given entrance." if self.poi else "Navigate to the given point.",
            self.journal,
            supervise=False,
        )
        self.runtime.emit(
            "policy.ready",
            profile="duplex_pointnav",
            camera="pinhole",
            arc_limit_m=self.arc,
            replay_fps=REPLAY_FPS,
        )

    def predict(self, observation):
        from abotn_evaluator.interface.point_goal import WaypointPrediction

        start = time.monotonic()
        if observation.step_count != self.steps:
            raise ValueError("out-of-order ABotN observation")
        # Only the front RGB and the current, egocentric target enter the model.
        frame = frame_at(observation.images["front"], self.steps)
        goal = tuple(map(float, observation.target_position))
        prompt = point_prompt(*goal)
        r = self.runtime
        r.observe(frame, decision=True, feedback="completed")
        ticket = r.ticket()
        if ticket is None:
            raise RuntimeError("no authority to submit a waypoint")
        if self.steps == 0:
            self.nav.reset(ticket.session_id, prompt)
        prediction = self.nav.predict(frame, point_goal=goal)
        r.emit("nav.prediction", **asdict(prediction), ticket=asdict(ticket), prompt=prompt, stale=False)
        action = "STOP" if prediction.stop else fit_prefix(prediction.points, self.arc)
        result = None

        def dispatch(approved):
            nonlocal result
            wire = waypoints(approved, self.poi)
            result = WaypointPrediction(
                waypoint=np.asarray(wire["waypoint"], dtype=np.float64),
                directions=np.asarray(wire["directions"], dtype=np.float64),
                arrive=wire["arrive"],
            )
            row = dict(
                frame_step=self.steps,
                target_position=goal,
                prompt=prompt,
                **wire,
                nav_ms=prediction.latency_ms,
                policy_s=time.monotonic() - start,
            )
            print(json.dumps(row, allow_nan=False), file=self.decisions, flush=True)
            return {"action_id": f"wp-{self.steps}"}

        if not r.commit(ticket, action, dispatch, evidence="pointnav") or result is None:
            raise RuntimeError("rejected ABotN action")
        self.steps += 1
        return result

    def finish(self, last_image, status):
        self.runtime.observe(
            frame_at(last_image, self.steps), decision=False, terminal=True, feedback="completed"
        )
        self.runtime.finish(status)

    def close(self):
        self.nav.close()
