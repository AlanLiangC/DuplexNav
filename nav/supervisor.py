"""Evidence-gated decisions for the supervised profile only.

All inputs come from the current instruction, the robot's own RGB stream and
the public LightNav response. No task numbers, maps or evaluator feedback.
"""

from __future__ import annotations

import math
import re
from collections import deque
from dataclasses import asdict

from nav.xvi_action import fit_prefix, head_pitch, turn


def tiny_motion(prediction):
    return max(math.hypot(x, y) for x, y, _ in prediction.points) < 0.05 and abs(
        prediction.points[-1][-1]
    ) < math.radians(15)


def stop_intent(prediction):
    return (prediction.pointing or {}).get("apos_state") == "stop" and tiny_motion(prediction)


def opposed_turns(history):
    return (
        len(history) >= 2
        and history[-1] * history[-2] < 0
        and min(abs(x) for x in list(history)[-2:]) >= 45
    )


class Supervisor:
    def __init__(self, *, verify_stop=True):
        self.verify_stop = verify_stop
        self.session = None
        self.home_turns = 0
        self.initialized = set()
        self.rotations = deque(maxlen=4)
        self.last_recovery = -100
        self.contradictions = 0
        self.checks = 0
        self.approached = False
        self.last_turn = 1
        self.head_adjustments = 0
        self.after_approach = False

    def start(self, ticket):
        if self.session != ticket.session_id:
            self.session = ticket.session_id
            self.rotations.clear()
            self.contradictions = self.checks = 0
            self.last_recovery = -100
            self.approached = self.after_approach = False
            # A newly activated return segment starts where the outward segment
            # ended. Look back before navigation, never replay motor commands.
            self.home_turns = (
                2 if is_return(ticket.instruction) and ticket.task_id in self.initialized else 0
            )
            self.initialized.add(ticket.task_id)

    def committed(self, action, cause):
        self.after_approach = cause == "confirm_approach"
        if self.after_approach:
            self.approached = True
        if cause == "turn_back":
            self.home_turns -= 1
        if isinstance(action, dict) and action.get("parameters", {}).get("operation") == "turn":
            degrees = action["parameters"]["angle_deg"]
            self.rotations.append(degrees)
            self.last_turn = math.copysign(1, degrees)
        else:
            self.rotations.clear()

    def decide(self, policy, ticket, frame, pred):
        r = policy.runtime
        if not self.verify_stop and pred.stop:
            return "STOP", "model"
        self.contradictions = self.contradictions + 1 if stop_intent(pred) else 0
        slow = bool(
            tiny_motion(pred)
            and pred.visible
            and len(self.rotations) >= 2
            and max(abs(v) for v in self.rotations) < 15
        )
        # A pointing token alone is never a replacement for the model's
        # decoded STOP. Require repeated disagreement and independent RGB evidence.
        if self.verify_stop and (pred.stop or self.contradictions >= 2 or slow or self.after_approach):
            self.checks += 1
            goal = policy.nav.instruction
            home = is_return(ticket.instruction)
            frames = [r.memory.home, frame] if home else [frame]
            question = (
                "Does the last image place the robot near the original departure location in image 1? "
                "Use distinctive furniture, walls or doors. The viewing angle can change."
                if home
                else "Is the robot currently standing right next to the final specified target? "
                "A distant object, a different object of the same color, or an item across an obstacle "
                "does not count. Give the visual reason. Target instruction: " + goal
            )
            ev = policy.vision.inspect(question, frames)
            r.emit(
                "vision.result",
                tool="stop",
                **asdict(ev),
                uncertainty=ev.uncertainty,
                stale=not r.current(ticket),
                model_stop=pred.stop,
                pointing_votes=self.contradictions,
            )
            if not r.current(ticket):
                return None, "expired"
            if ev.verdict == "yes" and ev.confidence >= 0.70:
                if not self.approached and not home and (frame.pitch_deg or 0) < 10:
                    close = policy.vision.inspect(
                        "Is there a continuous clear strip of visible floor from bottom center toward the "
                        "specified target, leaving room to take a short step directly forward? Say no "
                        "if an obstacle, stairs or furniture occupies that strip, if already against it, "
                        "or if the target is off to the side. Goal: " + goal,
                        [frame],
                    )
                    r.emit(
                        "vision.result",
                        tool="floor",
                        **asdict(close),
                        uncertainty=close.uncertainty,
                        stale=not r.current(ticket),
                    )
                    if not r.current(ticket):
                        return None, "expired"
                    if close.verdict == "yes" and close.confidence >= 0.82:
                        return fit_prefix([(0.28, 0, 0)], policy.arc_limit), "confirm_approach"
                if is_coverage(ticket.instruction):
                    self.remember_instance(policy, ticket, frame, ev)
                reason = "visually_supported" if pred.stop else "verified_stationary_intent"
                return "STOP", "reconfirmed_approach" if self.after_approach else reason
            if pred.stop and (self.checks >= 3 or ev.verdict == "unknown"):
                return "STOP", "model_unverified"
            # On a visual conflict see if an unobstructed short approach is
            # supported. Never extrapolate range from target pixels alone.
            if self.checks <= 2 and pred.visible and not home:
                closer = policy.vision.inspect(
                    "Is the stated target visible straight ahead with a clear, walkable strip of floor "
                    "between the camera and that target? Say no for obstacles, unclear target, or a "
                    "target outside the central third of the view. Goal: " + goal,
                    [frame],
                )
                r.emit(
                    "vision.result",
                    tool="approach",
                    **asdict(closer),
                    uncertainty=closer.uncertainty,
                    stale=not r.current(ticket),
                )
                if closer.verdict == "yes" and closer.confidence >= 0.8 and r.current(ticket):
                    self.contradictions = 0
                    return fit_prefix(
                        [(min(0.28, policy.arc_limit), 0, 0)], policy.arc_limit
                    ), "clear_approach"
            self.contradictions = 0
            r.emit("stage.stop_deferred", reason="insufficient_evidence", check=self.checks)
            return self.look_elsewhere(frame, r.decision)
        action = fit_prefix(pred.points, policy.arc_limit)
        if r.decision - self.last_recovery >= 3:
            if opposed_turns(self.rotations) and action["parameters"].get("operation") == "turn":
                self.last_recovery = r.decision
                return turn(self.last_turn * math.pi / 2), "break_turn_cycle"
            if r.memory.stagnant >= 2:
                return self.look_elsewhere(frame, r.decision)
        return action, "model"

    def look_elsewhere(self, frame, decision):
        self.last_recovery = decision
        if self.head_adjustments < 2 and (frame.pitch_deg or 0) < 10:
            self.head_adjustments += 1
            return head_pitch(17), "look_ahead"
        return turn(self.last_turn * math.pi / 2), "reobserve"

    def remember_instance(self, policy, ticket, frame, ev):
        r = policy.runtime
        item = r.active
        if not item or not r.current(ticket):
            return
        key = f"instance-{item.id}-{item.stage}"
        with r.gate:
            if r.current(ticket):
                r.record_sighting(key, frame, ev.confidence, ev.answer, near=True)


def is_coverage(goal):
    return bool(re.search(r"\b(?:find|approach|visit) every\b", goal, re.I))


def is_return(goal):
    return bool(
        re.search(
            r"\breturn to (?:the (?:place|spot|point) where you started|your original starting|the starting|the start)\b|"
            r"(?:返回|回到?|退回)(?:最初的?|原来的?|我们)?(?:起点|出发点|出发(?:时)?的(?:地方|位置)|起始位置)",
            goal,
            re.I,
        )
    )
