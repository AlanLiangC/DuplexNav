"""Bounded, evidence-directed checks of a recent report in the static XVI lab.

Motion proposals are committed by the same ticket gate as every other action.
An old target description alone is never sufficient to go exploring. Optional
monocular registration can support one short correction within the immediately
preceding walk. No command is replayed and this is not a hardware controller.
"""

from __future__ import annotations

import math

from brain.grounding import locate
from nav.geometry import DepthClient, motion_prior
from nav.registration import register_pair
from nav.trail import Corridor, point_on_ground, stride
from nav.visual_return import back_to_view
from nav.xvi_action import turn, wrap

# Local lab criterion for a requested close-up. Never used in SDK scoring.
NEAR_M = 1.1


def since_observation(legs, reference, frame):
    """Estimate which way to look, never how far to move.

    Reports can arrive several completed turns after the evidence. Interpolate
    the first turn when the image was sampled mid-action. A gap, unknown
    outcome or an expired window invalidates the angular estimate.
    """
    end, yaw = frame.step_id, 0.0
    for start, dest, action, status in reversed(legs):
        if end <= reference.step_id:
            break
        if end != dest.step_id or end <= start.step_id or status != "completed":
            return None
        fraction = min(1.0, (end - reference.step_id) / (end - start.step_id))
        yaw += fraction * motion_prior(action).yaw
        end = start.step_id
    return wrap(yaw) if end <= reference.step_id else None


def correction(leg, reference, frame, limit, depth_factory=DepthClient):
    """Constrain a correction by live two-way registration and a completed walk."""
    if not leg:
        return None, {}
    start, end, action, status = leg
    params = action.get("parameters", {})
    expected = motion_prior(action)
    if (
        status != "completed"
        or end.observation_id != frame.observation_id
        or not params.get("points")
        or params.get("reverse")
        or not -1.0 <= start.sim_time_s - reference.sim_time_s <= 4
        or expected.x < 0.24
        or abs(expected.y) > 0.18
        or abs(expected.yaw) > 0.4
    ):
        return None, {}
    depth = depth_factory()
    try:
        match = register_pair(depth.estimate(start), depth.estimate(frame))
    except Exception as exc:
        # Depth is optional in the non-spatial lab. A missing server never
        # licenses reversing according to the command length alone.
        return None, {"error": type(exc).__name__}
    finally:
        depth.close()
    info = {"source": start.observation_id, "observed": frame.observation_id}
    if not match:
        return None, info
    delta = match.delta
    info.update(method=match.method, relative=delta.values(), inliers=match.inliers)
    if (
        match.method not in {"bidirectional", "paired_flow"}
        or not match.reliable
        or match.inliers < 21
        or match.inliers < 0.4 * match.matches
        or delta.x < 0.24
        or abs(delta.y) > 0.17
        or abs(delta.yaw) > 0.38
        or expected.to(delta).length > 0.24
    ):
        return None, info
    return back_to_view(delta, min(limit, 0.42, delta.length * 0.8)), info


def range_check(frame, point, depth_factory=DepthClient):
    """Independent from the two-view language verdict. Unknown stays unknown."""
    if point is None:
        return {"error": "no_point"}
    depth = depth_factory()
    try:
        image = depth.estimate(frame)
        pos = point_on_ground(image, point)
        if not pos:
            return {"error": "unmapped_point"}
        x, y, z = pos
        if not all(map(math.isfinite, pos)) or x <= 0.04 or not -0.25 <= z <= 2.8:
            return {"error": "invalid_point"}
        angle, distance = math.atan2(y, x), math.hypot(x, y)
        corridor = Corridor(image)
        surface, _ = corridor.scan(angle, width=0.17)
        blocked = surface is not None and surface + 0.48 < distance
        return {
            "distance_m": distance,
            "bearing": angle,
            "clearance_m": corridor.capacity(angle),
            "obstructed": blocked,
            "near": distance <= NEAR_M and not blocked,
        }
    except Exception as exc:
        return {"error": type(exc).__name__}
    finally:
        depth.close()


class Revisit:
    """One bounded search per authority session. Only committed moves count."""

    def __init__(self, ticket, report_id, reference):
        self.session = ticket.session_id
        self.report_id = report_id
        self.reference = reference
        self.bearing = None
        self.may_correct = False
        self.moves = self.turns = self.approaches = 0

    def committed(self, action, cause):
        if isinstance(action, dict):
            self.moves += 1
            self.turns += int(cause == "reference_turn")
            self.approaches += int(cause == "reference_approach")

    def _phase(self, r, ticket, phase):
        with r.gate:
            if not r.current(ticket):
                return False
            r.active.review = phase
            r.emit(
                "reference.review",
                task_id=ticket.task_id,
                report_id=self.report_id,
                phase=phase,
                moves=self.moves,
            )
            r.save()
            return True

    def _locate(self, policy, ticket, frame):
        r = policy.runtime
        result = locate(policy.vision, ticket.instruction, frame)
        with r.gate:
            stale = not r.current(ticket)
            r.emit(
                "vision.result",
                tool="revisit_point",
                report_id=self.report_id,
                stale=stale,
                **result.result(),
            )
        if stale or not result.visible:
            return None
        return result.location.point

    def _recognition(self, policy, ticket, frame):
        r = policy.runtime
        if not self._phase(r, ticket, "measuring"):
            return None, "expired"
        point = self._locate(policy, ticket, frame)
        metrics = range_check(frame, point)
        with r.gate:
            stale = not r.current(ticket)
            r.emit(
                "reference.range",
                report_id=self.report_id,
                frame=frame.observation_id,
                point=point,
                threshold_m=NEAR_M,
                stale=stale,
                **metrics,
            )
            if stale:
                return None, "expired"
            if point is None:
                # The paired view may have caused the model to describe the
                # older picture. Keep looking locally, never steer to that
                # claim or accept it without an independent current point.
                return None
            r.active.review_anchor = r.memory.pin(frame)
            r.active.review_distance_m = metrics.get("distance_m")
            if metrics.get("near"):
                r.active.review = "near"
                return "STOP", "reference_matched"
        failed = ("STOP", "reference_unconfirmed")
        if metrics.get("error") or self.moves >= 5 or self.approaches >= 3:
            return failed
        bearing = metrics["bearing"]
        if abs(bearing) > math.radians(16 if metrics.get("obstructed") else 27):
            if self.turns < 2 and self._phase(r, ticket, "turning"):
                return turn(bearing), "reference_turn"
            return failed
        length = min(0.41, metrics["clearance_m"] or 0, metrics["distance_m"] - 0.77)
        if length >= 0.16 and self._phase(r, ticket, "approaching"):
            return stride(length, bearing, policy.arc_limit), "reference_approach"
        return failed

    def next(self, policy, ticket, frame):
        r = policy.runtime
        failed = ("STOP", "reference_unconfirmed")
        if not self.reference or frame.sim_time_s < self.reference.sim_time_s:
            return failed
        if not self._phase(r, ticket, "checking"):
            return None, "expired"
        if frame.step_id > self.reference.step_id:
            verdict = policy._reference_stop(ticket, frame, "reference_check")
            if verdict == "reference_recognized":
                checked = self._recognition(policy, ticket, frame)
                if checked is not None:
                    return checked
        if self.moves >= 5 or self.turns >= 2 or frame.sim_time_s - self.reference.sim_time_s > 40:
            return failed
        if self.bearing is None:
            if not self._phase(r, ticket, "locating"):
                return None, "expired"
            point = self._locate(policy, ticket, self.reference)
            if point is not None and r.current(ticket):
                raw = math.radians(110 * (0.5 - point[0] / 1000))
                old = range_check(self.reference, point)
                with r.gate:
                    if not r.current(ticket):
                        return None, "expired"
                    delta = since_observation(r.recent_legs, self.reference, frame)
                    self.bearing = wrap(raw - (delta or 0.0))
                    self.may_correct = (
                        delta is not None
                        and abs(delta) <= math.radians(32)
                        and abs(raw) > math.radians(23)
                        and old.get("distance_m", math.inf) <= 1.40
                        and not old.get("obstructed", True)
                    )
                    r.emit(
                        "reference.bearing",
                        report_id=self.report_id,
                        source=self.reference.observation_id,
                        observed=frame.observation_id,
                        original_rad=raw,
                        yaw_change_rad=delta,
                        hint_rad=self.bearing,
                        source_range_m=old.get("distance_m"),
                        correction_candidate=self.may_correct,
                    )
        if self.bearing is None or not r.current(ticket):
            return failed
        if not self.moves and self.may_correct:
            action, details = correction(r.last_leg, self.reference, frame, policy.arc_limit)
            if details:
                r.emit(
                    "reference.registration",
                    report_id=self.report_id,
                    accepted=action is not None,
                    stale=not r.current(ticket),
                    **details,
                )
            if action and self._phase(r, ticket, "adjusting"):
                return action, "reference_adjust"
        # Losing the object never justifies a name-only forward walk.
        if self.approaches or (abs(self.bearing) < math.radians(6) and self.turns):
            return failed
        if not self._phase(r, ticket, "turning"):
            return None, "expired"
        angle = 60 if self.turns else min(90, abs(math.degrees(self.bearing)) + 14)
        return turn(math.copysign(math.radians(angle), self.bearing)), "reference_turn"
