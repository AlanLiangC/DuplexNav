"""Trusted ABotN driver. Only the upstream evaluator sees the map and reference trajectory."""

import math
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from adapters.abotn.policy import REPLAY_FPS, PointPolicy
from adapters.abotn.renderer import renderer
from evaluation.reports import csv_file
from memory.journal import Journal, load, save


def config(split):
    from abotn_evaluator.poi_goal.evaluator import PoiGoalEvalConfig
    from abotn_evaluator.point_goal.evaluator import make_eval_config

    options = dict(render_url="pipe://render_gs", max_steps=100, save_render_images=False)
    if split == "poi":
        return PoiGoalEvalConfig(
            **options, collision_mode="hard", arrive_threshold=2.0, occ_dilation_meters=0.5
        )
    return make_eval_config(mode=split, **options)


def load_scene(task):
    from abotn_evaluator.scene import Episode, GaussianScene

    class SelectedScene(GaussianScene):
        def _load_all_episodes(self):
            ep = Episode.from_scene_dir(str(task.base / "annotations" / task.scene))
            ep._load_map_data(str(task.base / "occmaps" / task.scene))
            if ep.occ_map is None or ep.height_map is None or not ep.meta_data:
                raise ValueError(f"unusable collision/height maps for {task.scene}")
            self.episodes.append(ep)

    return SelectedScene(str(task.base / "annotations"), str(task.base / "occmaps"))


def replay(folder):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-framerate",
            str(REPLAY_FPS),
            "-i",
            str(folder / "frames/%08d.jpg"),
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-crf",
            "19",
            str(folder / "playback.mp4"),
        ],
        check=True,
    )


def metrics(task, raw):
    poi = task.split == "poi"
    if (raw["episode_id"], raw["task_id"]) != (task.scene, task.task):
        raise ValueError(f"task mismatch for {task.number}")
    if raw["status"] not in ({"stop", "max_steps", "collision"} if poi else {"stop", "max_steps"}):
        raise RuntimeError(f"unscored ABotN result {task.number}: {raw['status']}")
    fields = raw["metrics"]
    if poi and (fields["collision_mode"] != "hard" or fields["poi_name"] != task.poi):
        raise ValueError(f"wrong POI or collision mode for {task.number}")
    success = raw["success"] if poi else fields["success_new"]
    spl = raw["spl"] if poi else fields["spl_new"]
    collisions = fields["collision_count" if poi else "path_collision_count"]
    if not poi and success != (raw["success"] and collisions < (1 if task.split == "indoor" else 3)):
        raise ValueError("invalid PointBench collision accounting")
    if not 0 <= spl <= 1 or not math.isfinite(raw["distance_to_goal"]) or not 1 <= raw["steps"] <= 100:
        raise ValueError(f"invalid metrics for {task.number}")
    return dict(
        split=task.split,
        index=task.index,
        scene=task.scene,
        task=task.task,
        poi=task.poi,
        success=int(success),
        spl=spl,
        steps=raw["steps"],
        collisions=collisions,
        distance_m=raw["distance_to_goal"],
        travel_m=raw["travel_length"],
        reason=raw["status"],
    )


def evaluator_for_scene(task, root):
    from abotn_evaluator.poi_goal.evaluator import PoiGoalEvaluator
    from abotn_evaluator.point_goal.evaluator import PointGoalEvaluator

    # Construct once per scene. Each construction dilates the map in place.
    scene = load_scene(task)
    tasks = {t.task_id: t for t in scene.episodes[0].tasks}
    cls = PoiGoalEvaluator if task.split == "poi" else PointGoalEvaluator
    return cls(scene=scene, renderer=None, config=config(task.split), output_dir=str(root)), tasks


def run_task(root: Path, task, evaluator, original, pipe, epoch, arc):
    start = time.monotonic()
    poi = task.split == "poi"
    stage = root / "attempts" / uuid4().hex
    work = stage / task.scene / task.task
    work.mkdir(parents=True)
    frames = renderer(pipe, scale=1.5 if poi else 1.0)
    evaluator.output_dir = str(stage)
    evaluator.renderer = frames
    episode = evaluator.scene.episodes[0]
    episode.tasks = [original]
    journal = Journal(root.name, epoch, work)
    try:
        with (work / "decisions.jsonl").open("x") as file:
            agent = PointPolicy(journal, file, poi=poi, arc=arc)
            try:
                options = {"result_path": str(work / "poi_summary.json")} if poi else {}
                results = evaluator.evaluate(agent, **options)
                if len(results) != 1:
                    raise ValueError("expected exactly one ABotN result")
                row = metrics(task, load(work / "result.json"))
                if row["steps"] != agent.steps or len(frames.trajectory) != agent.steps + 1:
                    raise RuntimeError("render/decision/score count mismatch")
                agent.finish(frames.last_image, row["reason"])
            except BaseException:
                if agent.runtime:
                    agent.runtime.finish("aborted", failed=True)
                raise
            finally:
                agent.close()
    finally:
        journal.close()
    csv_file(work / "trajectory.csv", frames.trajectory, list(frames.trajectory[0]))
    replay(work)
    row.update(wall_s=round(time.monotonic() - start, 3), frames=len(frames.trajectory))
    save(work / "summary.json", row)
    target = root / task.directory
    target.parent.mkdir(exist_ok=True, parents=True)
    work.rename(target)
    work.parent.rmdir()
    stage.rmdir()
    return row
