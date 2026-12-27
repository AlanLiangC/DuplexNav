"""Explicit oracle-only grid diagnostics. No imports from here in any model process."""

from __future__ import annotations

import io
import json
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import breadth_first_order
from xvi_navbench.tasks.task_goals import display_stages

from brain.intents import classify
from contracts.messages import Command, Mode
from evaluation.catalog import HOME, dataset, episode
from memory.journal import Journal, save


class Unreachable(ValueError):
    pass


class Grid:
    def __init__(self, scene):
        with np.load(
            HOME / "dataset/development_assets/home10" / scene / "occ.npz", allow_pickle=False
        ) as g:
            self.step = float(g["grid_resolution"])
            self.origin = g["origin"]
            self.coverage = g["coverage"]
            self.occ = g["obstacles"]
        self.free = self.coverage & ~self.occ
        self.h, self.w = self.free.shape
        indices = np.arange(self.free.size).reshape(self.free.shape)
        valid = self.free.ravel()
        edge = np.vstack(
            [
                np.column_stack((a.ravel(), b.ravel()))
                for a, b in [(indices[:-1], indices[1:]), (indices[:, :-1], indices[:, 1:])]
            ]
        )
        a, b = edge[valid[edge].all(1)].T
        graph = csr_matrix((np.ones(len(a), dtype=np.uint8), (a, b)), shape=(valid.size, valid.size))
        self.graph = graph + graph.T
        self.yy, self.xx = np.indices(self.free.shape)

    def point(self, idx):
        return [int(idx % self.w), int(idx // self.w)]

    def start(self, pose):
        pos = (np.array([pose["x"], pose["y"]]) - self.origin) / self.step
        x, y = np.rint(pos).astype(int)
        if self.free[y, x]:
            return y * self.w + x, 0.0
        # Three starts in this release map to occupied cells. Expose the exact
        # diagnostic shift instead of silently changing the physical start.
        dist = np.where(self.free, np.hypot(self.xx - pos[0], self.yy - pos[1]), np.inf)
        nearest = int(dist.argmin())
        delta = float(dist.flat[nearest]) * self.step
        if delta > 0.20:
            raise Unreachable("起点附近无可用栅格")
        return nearest, delta

    def region(self, goal):
        target = np.zeros_like(self.free)
        for t in goal["targets"]:
            g = goal["maps"][t["map_id"]]
            ox, oy = g["origin"]
            h, w = g["shape"]
            valid = np.zeros(h * w, dtype=bool)
            valid[t["cell_ids"]] = True
            x = np.rint((self.origin[0] + self.xx * self.step - ox) / g["spacing_m"]).astype(int)
            y = np.rint((self.origin[1] + self.yy * self.step - oy) / g["spacing_m"]).astype(int)
            inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
            target[inside] |= valid[y[inside] * w + x[inside]]
        return target & self.free

    def plan(self, start, groups, *, any_order=False):
        routes = []
        remaining = dict(groups)
        while remaining:
            order, pred = breadth_first_order(
                self.graph, int(start), directed=True, return_predecessors=True
            )
            keys = list(remaining) if any_order else [next(iter(remaining))]
            ends = np.logical_or.reduce([remaining[k] for k in keys]).ravel()
            reachable = order[ends[order]]
            if not len(reachable):
                raise Unreachable("目标区域与当前位置在四邻域中不连通")
            end = int(reachable[0])
            stage = next(k for k in keys if remaining[k].flat[end])
            points = [end]
            while points[-1] != start:
                points.append(int(pred[points[-1]]))
            routes.append({"stage": stage, "points": [self.point(i) for i in reversed(points)]})
            del remaining[stage]
            start = end
        return routes


@lru_cache(maxsize=10)
def grid(scene):
    return Grid(scene)


class Exercise:
    def __init__(self, n):
        item = episode(n)
        entry = dataset().episodes[n - 1]
        self.grid = grid(item["scene"])
        self.origin, self.snap = self.grid.start(entry["start"])
        goal = entry["metadata"]["navigation_goal"]
        self.any_order = "requirements" in goal
        self.groups = {s["order"]: self.grid.region(s["goal"]) for s in display_stages(goal)}

    def plan(self):
        return self.grid.plan(self.origin, self.groups, any_order=self.any_order)

    def render(self):
        g = self.grid
        pixels = np.full((g.h, g.w, 3), [12, 18, 26], np.uint8)
        pixels[g.coverage] = [39, 55, 68]
        pixels[g.occ] = [82, 102, 117]
        colors = [[47, 179, 154], [221, 174, 96], [152, 122, 221], [104, 170, 230]]
        for i, mask in enumerate(self.groups.values()):
            pixels[mask] = colors[i % len(colors)]
        b = io.BytesIO()
        Image.fromarray(np.flipud(pixels)).save(b, "PNG")
        return b.getvalue()


def audit(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    results = []
    for n in range(1, 401):
        try:
            e = Exercise(n)
            routes = e.plan()
            for route in routes:
                steps = np.asarray(route["points"])
                assert e.grid.free[steps[:, 1], steps[:, 0]].all()
                assert (np.abs(np.diff(steps, axis=0)).sum(axis=1) == 1).all()
                assert e.groups[route["stage"]][steps[-1, 1], steps[-1, 0]]
            row = dict(
                number=n,
                reachable=True,
                stages=len(routes),
                snap_m=e.snap,
                length_m=sum(len(t["points"]) - 1 for t in routes) * e.grid.step,
            )
        except Unreachable as exc:
            row = dict(number=n, reachable=False, reason=str(exc))
        results.append(row)
    stats = dict(
        mode="oracle_debug",
        disclaimer="Grid connectivity only. No model or G1 physics.",
        count=len(results),
        reachable=sum(r["reachable"] for r in results),
        snapped=[r["number"] for r in results if r.get("snap_m")],
    )
    save(out / "connectivity.json", {**stats, "episodes": results})
    print(stats)


def run_debug(root, spec):
    from evaluation.runner import now, start_attempt

    if spec.mode != Mode.DEBUG:
        raise PermissionError("requires oracle_debug")
    n = spec.episode_ids[0]
    attempt = start_attempt(root, n)
    jr = Journal(root.name, n, attempt)
    seq, state, reason, elapsed = 1, "RUNNING", None, 0
    seen = set()
    instructions = (s for s in spec.interventions)
    pending = list(instructions)
    save(root / "status.json", dict(status="running", updated=now()))
    try:
        e = Exercise(n)
        g = e.grid
        plan = e.plan()
        here = g.point(e.origin)
        completed, track = [], [here]
        detour = False
        offset = 0
        hold_since = None
        path = attempt / "commands.jsonl"

        def emit(kind, **payload):
            jr.emit(kind, payload, version=seq, session="grid", frame=None)

        def update():
            save(
                attempt / "state.json",
                dict(
                    run_id=root.name,
                    epoch=n,
                    seq=jr.seq,
                    state=state,
                    reason=reason,
                    goal_version=seq,
                    session_id="grid",
                    step_id=elapsed,
                    sim_time_s=None,
                    grid=dict(
                        width=g.w,
                        height=g.h,
                        step_m=g.step,
                        snap_m=e.snap,
                        points=track,
                        remaining=plan,
                        completed=completed,
                        start=g.point(e.origin),
                        current=here,
                        detour=detour,
                    ),
                    held_since_ms=hold_since,
                    submitted=elapsed,
                    tasks=[],
                    monitors={},
                    dialogue=[],
                ),
            )

        emit("grid.started", number=n, snap_m=e.snap, steps=sum(len(p["points"]) - 1 for p in plan))
        while plan:
            if (root / "abort").exists():
                reason = "aborted"
                break
            if state == "HELD" and time.time() * 1000 - hold_since > 75000:
                reason = "hold_expired"
                break
            incoming = []
            if path.is_file():
                with path.open("rb") as f:
                    f.seek(offset)
                    while line := f.readline():
                        if not line.endswith(b"\n"):
                            break
                        offset = f.tell()
                        incoming.append(Command.model_validate(json.loads(line)["command"]))
            for entry in pending[:]:
                if elapsed >= entry.after_action:
                    incoming.append(entry.command)
                    pending.remove(entry)
            for command in incoming:
                if command.event_id in seen:
                    continue
                seen.add(command.event_id)
                action = command.kind if command.kind == "point" else classify(command).intent.value
                if command.epoch not in (None, n) or command.goal_version not in (None, seq):
                    emit("command.rejected", event_id=command.event_id, reason="expired")
                    continue
                if action == "hold":
                    state, hold_since = "HELD", int(time.time() * 1000)
                elif action == "resume":
                    state, hold_since = "RUNNING", None
                elif action in {"end", "cancel"}:
                    reason = "user_end"
                elif action == "point":
                    x, y = command.point
                    if not (0 <= x < g.w and 0 <= y < g.h and g.free[y, x]):
                        emit("command.rejected", event_id=command.event_id, reason="请选择可通行的栅格")
                        continue
                    mask = np.zeros_like(g.free)
                    mask[y, x] = True
                    try:
                        plan = g.plan(
                            here[1] * g.w + here[0],
                            {0: mask, **{k: v for k, v in e.groups.items() if k not in completed}},
                        )
                    except Unreachable as exc:
                        emit("command.rejected", event_id=command.event_id, reason=str(exc))
                        continue
                    seq += 1
                    detour = True
                else:
                    emit(
                        "command.rejected",
                        event_id=command.event_id,
                        reason="真值调试仅支持地图点选、暂停、恢复和结束",
                    )
                    continue
                emit("command.accepted", event_id=command.event_id, intent=action, state=state)
            if reason:
                break
            if state == "RUNNING":
                current = plan[0]
                for _ in range(min(3, len(current["points"]) - 1)):
                    current["points"].pop(0)
                    here = current["points"][0]
                    track.append(here)
                    elapsed += 1
                if len(current["points"]) == 1:
                    order = plan.pop(0)["stage"]
                    if order:
                        completed.append(order)
                    else:
                        detour = False
                        seq += 1
                    emit("grid.reached", stage=order, point=here, step=elapsed)
            update()
            time.sleep(0.12)
        state = "ENDED"
        reason = reason or "grid_exhausted"
        emit("grid.ended", reason=reason, steps=elapsed)
        update()
        save(attempt / "route.json", dict(points=track, complete=not plan, snap_m=e.snap, steps=elapsed))
        save(
            root / "status.json",
            dict(status="completed" if not plan else "ended", reason=reason, updated=now()),
        )
        return 0
    except Exception as exc:
        save(root / "status.json", dict(status="failed", reason=str(exc)[:300], updated=now()))
        raise
    finally:
        jr.close()


if __name__ == "__main__":
    audit(Path("artifacts/verification"))
