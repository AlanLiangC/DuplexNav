"""XVI local driver with a per-action acceptance handshake and a filtered RGB channel."""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path
from uuid import uuid4

from local400.driver import Ended, PolicyError, commands, next_frame, public
from local400.evidence import export, video, write_csv
from local400.local_sim import LocalBench
from local400.setup import RELEASE, configuration, read
from xvi_navbench.tasks.config import load_config
from xvinavbench_server.cli import _bundled_sim_python, _prepare_sim_pkg_overlay

from adapters.xvi.worker import receive, send
from contracts.messages import Mode, Profile, RunSpec
from evaluation.catalog import EXPECTED, HOME, episode
from memory.journal import save

ROOT = Path(__file__).resolve().parents[2]
TERMINAL = {"completed", "failed", "cancelled", "interrupted", "superseded"}


class UserEnd(Exception):
    pass


def model_frame(obs: dict):
    """Allowlist even the nested head field. Never forward full SDK dictionaries."""
    row = public(obs)
    wire = {
        k: row[k]
        for k in ("observation_id", "step_id", "timestamp_s", "rgb_b64", "previous_action_status")
        if k in row
    }
    if isinstance(row.get("head"), dict) and "pitch_deg" in row["head"]:
        wire["head"] = {"pitch_deg": float(row["head"]["pitch_deg"])}
    return wire


def prepare(scope, path: Path, gpu: int, stream: bool):
    if os.environ.get("ACCEPT_EULA") != "Y" or os.environ.get("OMNI_KIT_ACCEPT_EULA") != "YES":
        raise RuntimeError("NVIDIA license has not been accepted for this installation")
    wrapper = _bundled_sim_python()
    if not os.access(wrapper, os.X_OK):
        wrapper.chmod(0o755)
    os.environ["XVI_PKG_ROOT"] = str(_prepare_sim_pkg_overlay(HOME))
    os.environ["DUPLEX_SIM_WRAPPER"] = str(wrapper)
    os.environ["XVI_ORIG_LD_LIBRARY_PATH"] = os.getenv("LD_LIBRARY_PATH", "")
    script = ROOT / "scripts/owner-python.sh" if stream else wrapper
    sim_home = Path(os.environ["DUPLEX_LOCAL"]) / "sim_home" / f"gpu{gpu}"
    sim_home.mkdir(exist_ok=True, parents=True)
    os.environ["HOME"] = str(sim_home)
    p = HOME / "runtime"
    cfg = configuration(p, p / "robot", path, script, p / "render", gpu)
    bench = LocalBench(load_config(cfg), scope)
    if (
        not bench.dataset_validation["valid"]
        or bench.dataset.fingerprint != EXPECTED
        or bench.dataset.release.name != RELEASE
    ):
        raise RuntimeError("invalid runtime data")
    tasks = bench.catalog()["episodes"]
    if len(tasks) != 400:
        raise RuntimeError("unexpected task count")
    for i, task in enumerate(tasks, 1):
        item = episode(i)
        if (
            task["index"] != i - 1
            or task["episode_id"] != item["sdk_id"]
            or task["instruction"] != item["instruction"]
            or task["scene_id"] != item["sdk_scene"]
        ):
            raise RuntimeError(f"task #{i} does not match verified release")
    return bench, tasks


class Peer:
    def __init__(self, scope, run_id: str, spec: RunSpec):
        self.mode = spec.mode
        self.sock, child = socket.socketpair()
        self.sock.settimeout(305)
        self.reader = self.sock.makefile("rb")
        env = dict(
            os.environ,
            CUDA_VISIBLE_DEVICES="",
            PYTHONPATH=os.pathsep.join([str(ROOT), os.environ["XVI_REPO"]]),
        )
        for key in list(env):
            if key.startswith(("XVI_", "ISAAC", "OMNI_", "DUPLEX_SECRET", "DUPLEX_PASSWORD")):
                env.pop(key)
        with child:
            self.proc = scope.popen(
                [sys.executable, "-u", "-m", "adapters.xvi.worker", str(child.fileno())],
                cwd=ROOT,
                env=env,
                pass_fds=(child.fileno(),),
            )
        self.scope = scope
        cfg = spec.model_dump(mode="json", exclude={"episode_ids", "request_id"})
        self.request({"run_id": run_id, **cfg})

    def request(self, message, *, expect="ready"):
        send(self.sock, message)
        msg = receive(self.reader)
        if msg.get("kind") == "end":
            raise UserEnd(msg["reason"])
        if msg.get("kind") != expect:
            raise PolicyError(msg.get("error", "Unexpected response from policy"))
        return msg

    def close(self):
        try:
            send(self.sock, {"kind": "close"})
        except OSError:
            pass
        self.reader.close()
        self.sock.close()
        self.scope.stop(self.proc)


def _wait(call, action, cursor, peer, stream):
    deadline = time.monotonic() + 600
    identity = action["action_id"]
    if stream:
        # Do not hand progress frames to act(). Only a frame marked by the
        # official action owner with a matching ID may trigger a decision.
        last_status = time.monotonic()
        while time.monotonic() < deadline:
            page = call("public_rgb", {"after": cursor, "wait": 0.15})
            if page["done"]:
                raise Ended()
            for f in page["frames"]:
                cursor = f["sequence"]
                obs = f["observation"]
                if any(
                    m.get("action_id") == identity and obs["step_id"] >= m["end_step"]
                    for m in f["decisions"]
                ):
                    action = call("status", {"id": identity})["action"]
                    if action["status"] not in TERMINAL:
                        raise RuntimeError("decision precedes terminal executor status")
                    return cursor, obs, action
                if cursor > 1:
                    send(peer.sock, {"kind": "progress", "obs": model_frame(obs)})
            if time.monotonic() - last_status > 4 or action["status"] in TERMINAL:
                action = call("status", {"id": identity})["action"]
                last_status = time.monotonic()
                if action["status"] in TERMINAL and action.get("start_step") is None:
                    break
    while action["status"] not in TERMINAL:
        if time.monotonic() > deadline:
            raise TimeoutError("action exceeded 600 s")
        action = call("status", {"id": identity})["action"]
    cursor, obs = next_frame(call, cursor, action)
    return cursor, obs, action


def play(bench, folder: Path, peer: Peer, stream: bool):
    result = folder / "result.json"

    def call(op, payload=None):
        if result.exists():
            raise Ended()
        return bench.call(op, payload)

    with (folder / "decisions.jsonl").open("w", buffering=1) as log:

        def record(**fields):
            print(json.dumps(fields, allow_nan=False), file=log)

        obs = call("start", {"request_id": "start"})["observation"]
        page = call("frame", {"after": 0, "wait": 0})
        cursor = max(
            (f["sequence"] for f in page["frames"] if f["observation"]["step_id"] == obs["step_id"]),
            default=0,
        )
        while not obs.get("done"):
            key = uuid4().hex
            call("policy/begin", {"inference_id": key, "request_id": "begin-" + key})
            start = time.monotonic()
            response = peer.request({"kind": "decision", "obs": model_frame(obs)}, expect="action")
            moves, stop = commands(response["action"])
            if len(moves) + int(stop) != 1:
                raise PolicyError("only one bounded action or an explicit STOP is permitted")
            record(
                inference=key,
                frame_step=obs["step_id"],
                policy_s=time.monotonic() - start,
                actions=moves,
                stop=stop,
            )
            if stop:
                call("finish", {"reason": "model_stop"})
                send(peer.sock, {"kind": "accepted", "action_id": "STOP"})
                return
            action = call(
                "actions",
                {
                    "request_id": key + "-0",
                    "inference_id": key,
                    "action": moves[0],
                    "source_observation_id": obs["observation_id"],
                },
            )["action"]
            send(peer.sock, {"kind": "accepted", "action_id": action["action_id"]})
            cursor, obs, action = _wait(call, action, cursor, peer, stream)
            record(
                inference=key,
                action_id=action["action_id"],
                status=action["status"],
                start=action.get("start_step"),
                end=action.get("end_step"),
                next_frame_step=obs["step_id"],
            )
            obs = dict(obs, previous_action_status=action["status"])


def run_episode(bench, peer: Peer, task: dict, attempt: Path, epoch: int, stream: bool, third=False):
    """Export only SDK-scored physical results. A policy exception never becomes a STOP."""
    folder = bench.reset(task)
    peer.request(dict(kind="reset", epoch=epoch, instruction=task["instruction"], attempt=str(attempt)))
    result = folder / "result.json"
    manual_reason = None
    try:
        play(bench, folder, peer, stream)
    except Ended:
        pass
    except UserEnd as e:
        if peer.mode != Mode.LAB:
            raise RuntimeError("end is only valid in interactive mode") from e
        manual_reason = str(e)
        # Explicit non-STOP termination flushes the RGB archive and leaves
        # the scorer's normal completion and stop conditions untouched.
        bench.call("finish", {"reason": "client_closed_without_stop"})
    except Exception:
        # A fall, budget limit or watchdog can finish while an action is pending.
        for _ in range(30):
            if result.exists():
                break
            time.sleep(0.1)
        if not result.exists():
            raise
    deadline = time.monotonic() + 120
    flush = folder / "physics_complete.json"
    while not (result.exists() and flush.exists()):
        if time.monotonic() > deadline:
            raise TimeoutError("recording flush failed")
        time.sleep(0.1)
    if not read(flush).get("ready"):
        raise RuntimeError("incomplete simulator recording")
    raw = read(result)
    peer.request(
        {
            "kind": "finish",
            "reason": manual_reason or raw["finish_reason"],
            "failed": not manual_reason and raw["status"] != "completed",
        }
    )
    save(
        attempt / "execution.json",
        {
            k: raw[k]
            for k in (
                "status",
                "finish_reason",
                "episode_id",
                "env_steps",
                "evaluator_live_replay_match",
                "session_id",
            )
            if k in raw
        },
    )
    if manual_reason:
        import shutil

        row = dict(
            number=task["index"] + 1,
            episode_id=task["episode_id"],
            scene=task["scene_id"],
            family=task["task_family"],
            instruction=task["instruction"],
            status="ended",
            steps=raw.get("env_steps"),
            reason=manual_reason,
            warnings=[],
        )
        for name in ("decisions.jsonl", "final_front.jpg"):
            if (folder / name).exists():
                shutil.copyfile(folder / name, attempt / name)
        write_csv(
            attempt / "trajectory.csv",
            ["step_id", "timestamp_s", "x", "y", "z", "yaw_rad", "pitch_rad", "roll_rad"],
            (
                dict(step_id=v["step_id"], timestamp_s=v["timestamp_s"], **v["pose"])
                for v in raw.get("trace", [])
            ),
        )
        try:
            row["rgb_count"] = video(folder, attempt)
        except Exception as exc:
            row["warnings"].append("video: " + str(exc))
    else:
        row = export(
            bench.dataset, task, folder, raw, attempt, True, make_third_person=third, cfg=bench.cfg
        )
    if not row["warnings"]:
        bench.exported = folder
    return row


def uses_stream(spec: RunSpec):
    return spec.mode == Mode.LAB or spec.policy_profile in (
        Profile.PROGRESS,
        Profile.DUPLEX,
        Profile.SPATIAL,
    )
