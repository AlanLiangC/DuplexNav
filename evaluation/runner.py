"""Resumable Home10 execution with immutable input manifests and explicit attempts."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from xvi_navbench.tasks.processes import ProcessScope

from adapters.xvi.driver import Peer, UserEnd, prepare, run_episode, uses_stream
from contracts.messages import Command, Mode, Profile, RunSpec
from evaluation.catalog import catalog, episode
from evaluation.reports import summarize
from memory.journal import load, save

ROOT = Path(__file__).resolve().parents[1]
RUNS = Path(os.environ.get("DUPLEX_RUNS", ROOT / "artifacts/runs")).resolve()
LOCAL = Path(os.environ.get("DUPLEX_LOCAL", ROOT / ".local"))
COMPLETE = {"completed", "failed", "partial", "aborted", "ended"}


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def source_files(root):
    for name in (
        "adapters",
        "adapters/xvi",
        "adapters/abotn",
        "runtime",
        "nav",
        "brain",
        "memory",
        "contracts",
        "evaluation",
    ):
        yield from sorted((root / name).glob("*.py"))
    yield root / "scripts/owner-python.sh"


def source_hash(root=ROOT):
    h = hashlib.sha256()
    for p in source_files(root):
        h.update(str(p.relative_to(root)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def config_hash(cfg):
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()


def create_run(spec: RunSpec, *, run_id=None, frozen=None) -> Path:
    key = run_id or datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
    if not re.fullmatch("[A-Za-z0-9_-]{1,80}", key):
        raise ValueError("invalid run ID")
    root = RUNS / spec.mode.value / key
    c = catalog()
    if spec.mode != Mode.DEBUG and not c["sdk_list_verified"]:
        raise ValueError("SDK CLI list has not been verified against the runtime catalog")
    cfg = spec.model_dump(mode="json")
    manifest = dict(
        run_id=key,
        created=now(),
        spec=cfg,
        release=c["release"],
        dataset=c["fingerprint"],
        source_sha256=source_hash() if frozen is None else frozen["source_sha256"],
        config_sha256=config_hash(cfg),
        sdk="0.1.1",
        hardware=load(LOCAL / "hardware.json", {}),
        models=load(LOCAL / "services.json", {}),
        selection=[
            {k: episode(n)[k] for k in ("number", "scene", "family", "sdk_id", "instruction")}
            for n in spec.episode_ids
        ],
    )
    root.mkdir(parents=True, exist_ok=False)
    # Keep a minimal, credential-free source snapshot. Long campaigns can be
    # resumed with it after a deployment has changed the working tree.
    checkout = ROOT
    if frozen:
        manifest["repeated_from"] = dict(run_id=frozen["run_id"], config_sha256=frozen["config_sha256"])
        checkout = frozen["path"] / "source"
    for p in source_files(checkout):
        dest = root / "source" / p.relative_to(checkout)
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(p, dest)
    if source_hash(root / "source") != manifest["source_sha256"]:
        raise RuntimeError("source changed during snapshot")
    save(root / "manifest.json", manifest)
    save(root / "status.json", dict(status="queued", updated=now()))
    if spec.mode != Mode.DEBUG:
        summarize(root, final=False)
    return root


def shard(numbers, count):
    groups = defaultdict(list)
    for n in numbers:
        groups[episode(n)["scene"]].append(n)
    result = [[] for _ in range(count)]
    # Split large scenes into balanced blocks. A single owner reuses an
    # environment within a scene only after the SDK confirms a clean reset.
    block = max(1, (len(numbers) + count - 1) // count)
    chunks = []
    for ids in groups.values():
        # Families are contiguous in the official list. Interleave long and
        # short episodes across workers without reloading a scene per trial.
        splits = (len(ids) + block - 1) // block
        chunks.extend(ids[i::splits] for i in range(splits))
    for chunk in sorted(chunks, key=len, reverse=True):
        min(result, key=len).extend(chunk)
    return result


def start_attempt(root: Path, n: int):
    folder = root / "episodes" / f"{n:04d}"
    parent = folder / "attempts"
    parent.mkdir(parents=True, exist_ok=True)
    seq = max((int(p.name) for p in parent.iterdir() if p.name.isdigit()), default=0) + 1
    attempt = parent / f"{seq:04d}"
    attempt.mkdir()
    # Clear only previously published hard links, never their source attempts.
    for p in folder.iterdir():
        if p.is_file() and p.name != "current.json":
            p.unlink()
    save(folder / "current.json", dict(attempt=seq, started=now()))
    return attempt


def publish(attempt: Path, row: dict):
    save(attempt / "summary.json", row)
    folder = attempt.parents[1]
    for name in (
        "metrics.json",
        "playback.mp4",
        "third_person.mp4",
        "map.png",
        "trajectory.csv",
        "final_front.jpg",
        "final_third_person.jpg",
        "decisions.jsonl",
        "events.jsonl",
        "state.json",
        "execution.json",
        "summary.json",
    ):
        p = attempt / name
        if p.is_file():
            tmp = folder / ("." + name + ".tmp")
            tmp.unlink(missing_ok=True)
            try:
                os.link(p, tmp)
            except OSError:
                shutil.copyfile(p, tmp)
            tmp.replace(folder / name)


def worker(root, gpu, numbers, worker_id, third):
    manifest = load(root / "manifest.json")
    spec = RunSpec.model_validate(manifest["spec"])
    if spec.mode == Mode.DEBUG:
        raise PermissionError("debug runs cannot start a simulator")
    key = manifest["run_id"]
    status = root / f"worker-{worker_id}.json"
    runtime = root / "runtime" / f"{worker_id}-{uuid4().hex[:6]}"
    stream = uses_stream(spec)
    with ProcessScope() as scope:
        bench, tasks = prepare(scope, runtime, gpu, stream)
        peer = None
        errors = 0
        try:
            for n in numbers:
                if (root / "abort").exists():
                    break
                if shutil.disk_usage(root).free < 2 * 2**30:
                    raise RuntimeError("insufficient project storage")
                task = tasks[n - 1]
                if load(root / "episodes" / f"{n:04d}" / "summary.json", {}).get("status") == "completed":
                    continue
                attempt = start_attempt(root, n)
                print(now(), "start", n, "GPU", gpu, "attempt", attempt.name, flush=True)
                save(
                    status,
                    dict(number=n, gpu=gpu, attempt=int(attempt.name), status="loading", updated=now()),
                )
                base = dict(
                    number=n,
                    episode_id=task["episode_id"],
                    family=task["task_family"],
                    scene=task["scene_id"],
                    instruction=task["instruction"],
                )
                try:
                    if peer is None:
                        peer = Peer(scope, key, spec)
                    row = run_episode(
                        bench, peer, task, attempt, (int(attempt.name) - 1) * 400 + n, stream, third
                    )
                except KeyboardInterrupt:
                    publish(attempt, dict(**base, status="aborted", reason="process_interrupted"))
                    raise
                except UserEnd as end:
                    row = dict(**base, status="ended", reason=str(end))
                except Exception as exc:
                    traceback.print_exc()
                    row = dict(**base, status="unscored", reason=f"{type(exc).__name__}: {exc}"[:700])
                    if peer:
                        peer.close()
                        peer = None
                    bench.close()
                publish(attempt, row)
                print(
                    now(),
                    n,
                    row["status"],
                    row.get("success"),
                    row.get("reason"),
                    row.get("warnings"),
                    flush=True,
                )
                errors = errors + 1 if row["status"] == "unscored" else 0
                save(
                    status,
                    dict(number=n, gpu=gpu, attempt=int(attempt.name), status=row["status"], updated=now()),
                )
                if errors >= 3:
                    raise RuntimeError(
                        "three consecutive unscored attempts, inspect worker and simulator logs"
                    )
        finally:
            if peer:
                peer.close()
            bench.close()


def same_versions(saved: dict, installed: dict, spec: RunSpec | None = None) -> bool:
    """Read early manifests written before optional services were inventoried.

    All recorded revisions, hashes and runtime versions must still match.
    Accept only the specific metadata additions made during that migration.
    """
    if saved == installed:
        return True
    if (
        spec
        and spec.mode == Mode.EVAL
        and spec.policy_profile in (Profile.BASE, Profile.PROGRESS, Profile.DUPLEX)
    ):
        # These profiles cannot request depth, speech or the stimuli model.
        # Ignore *new* metadata about those services only. Versions already
        # present in the original manifest are still checked below.
        installed = json.loads(json.dumps(installed))
        for section, keys in (
            (None, ("geometry", "recognizer", "stimuli")),
            ("inputs", ("moge", "asr_zh", "stimuli")),
            ("upstream", ("MoGe", "utils3d-moge")),
        ):
            before = saved if section is None else saved.get(section, {})
            after = installed if section is None else installed.get(section, {})
            for key in keys:
                if key not in before:
                    after.pop(key, None)
    expected = json.loads(json.dumps(saved))
    inputs = expected.get("inputs", {})
    vision = inputs.get("vision", {})
    if vision.get("repo") == "Qwen3.8-27B":
        vision["repo"] = "models/Qwen/Qwen3.8-27B"
    if "stimuli" not in inputs and "stimuli" in installed.get("inputs", {}):
        inputs["stimuli"] = {
            "repo": "models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
            "revision": "0c0e3051f131929182e2c023b9537f8b1c68adfe",
        }
    if "Speech-097dfe9e2f" in installed.get("upstream", {}):
        expected.get("upstream", {}).setdefault("Speech-097dfe9e2f", "097dfe9e2f")
    return installed == expected


def validated(root: Path):
    manifest = load(root / "manifest.json")
    if manifest["config_sha256"] != config_hash(manifest["spec"]):
        raise RuntimeError("the run's frozen configuration has changed")
    spec = RunSpec.model_validate(manifest["spec"])
    if manifest["dataset"] != catalog()["fingerprint"]:
        raise RuntimeError("dataset changed since run creation")
    selected = [(r["number"], r["sdk_id"], r["instruction"]) for r in manifest["selection"]]
    if selected != [(n, episode(n)["sdk_id"], episode(n)["instruction"]) for n in spec.episode_ids]:
        raise RuntimeError("task list changed since run creation")
    if manifest["source_sha256"] != source_hash(root / "source"):
        raise RuntimeError("the run's frozen source snapshot has changed")
    if manifest["models"] and not same_versions(
        manifest["models"], load(LOCAL / "services.json", {}), spec
    ):
        raise RuntimeError("versions differ from the original run")
    return manifest, spec


def repeat_run(path, *, run_id=None, episodes=None):
    """Re-execute a trusted local benchmark snapshot as a separate run."""
    manifest, spec = validated(path)
    if spec.mode != Mode.EVAL:
        raise ValueError("only a Home10 benchmark can be repeated from this entry point")
    if episodes is not None and not set(episodes) <= set(spec.episode_ids):
        raise ValueError("the requested task is not present in the source benchmark")
    cfg = spec.model_dump(exclude={"request_id"})
    if episodes is not None:
        cfg.update(episode_ids=episodes)
    return create_run(RunSpec.model_validate(cfg), run_id=run_id, frozen=dict(manifest, path=path))


def execute(root: Path, gpus: list[int], *, third=False):
    root = root.resolve()
    manifest, spec = validated(root)
    if spec.mode == Mode.DEBUG:
        from evaluation.oracle import run_debug

        return run_debug(root, spec)
    source = root / "source"
    if not gpus or min(gpus) < 0:
        raise ValueError("expected GPU IDs")
    processes = []
    cancelled = False

    def stop(*_):
        nonlocal cancelled
        cancelled = True
        for p in processes:
            if p.poll() is None:
                p.terminate()

    lock = (root / ".lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    old = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        if (root / "abort").exists() and load(root / "status.json", {}).get("status") == "aborted":
            (root / "abort").rename(root / ("aborted-" + uuid4().hex))
        save(root / "status.json", dict(status="running", pid=os.getpid(), updated=now(), gpus=gpus))
        remaining = [
            n
            for n in spec.episode_ids
            if load(root / "episodes" / f"{n:04d}" / "summary.json", {}).get("status") != "completed"
        ]
        groups = shard(remaining, min(len(gpus), max(1, len(remaining))))
        urls = os.getenv("DUPLEX_NAV_URLS", "").split(",")
        for i, numbers in enumerate(groups):
            if not numbers or cancelled:
                continue
            args = [
                sys.executable,
                "-u",
                "-m",
                "evaluation.runner",
                "worker",
                str(root),
                "--gpu",
                str(gpus[i]),
                "--worker",
                str(i),
                "--episodes",
                ",".join(map(str, numbers)),
            ]
            if third:
                args.append("--third")
            env = os.environ.copy()
            env.update(
                DUPLEX_ROOT=str(source),
                DUPLEX_LOCAL=str(LOCAL),
                DUPLEX_RUNS=str(RUNS),
                PYTHONPATH=os.pathsep.join([str(source), os.environ["XVI_REPO"]]),
            )
            if urls[0]:
                env["LIGHTNAV_URL"] = urls[i % len(urls)]
            with (root / f"worker-{i}.log").open("a") as log:
                processes.append(
                    subprocess.Popen(args, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=source)
                )
        last = 0
        while any(p.poll() is None for p in processes):
            if (root / "abort").exists() and not cancelled:
                stop()
            if time.monotonic() - last > 8:
                summarize(root, final=False)
                last = time.monotonic()
            time.sleep(0.4)
        summary = summarize(root)
        done = summary["micro"]["scored"]
        status = (
            "aborted"
            if cancelled
            else "completed"
            if done == len(spec.episode_ids)
            else "ended"
            if summary["counts"].get("ended")
            else "partial"
            if done
            else "failed"
        )
        save(
            root / "status.json",
            dict(status=status, updated=now(), gpus=gpus, returncodes=[p.returncode for p in processes]),
        )
        print(status, summary["micro"], flush=True)
        return 0 if status in {"completed", "ended"} else 2
    except BaseException as exc:
        stop()
        save(root / "status.json", dict(status="failed", updated=now(), reason=str(exc)[:300]))
        raise
    finally:
        for p in processes:
            p.wait()
        for sig, handler in old.items():
            signal.signal(sig, handler)
        lock.close()


def parse_numbers(value):
    numbers = []
    for group in value.split(","):
        start, sep, end = group.partition("-")
        numbers.extend(range(int(start), int(end if sep else start) + 1))
    return numbers


def main():
    if sys.argv[1:2] == ["abotn"]:
        from evaluation.abotn import main as abotn_main

        return abotn_main(sys.argv[2:])
    p = argparse.ArgumentParser(epilog="ABotN PointBench / POIBench: scripts/bench.sh abotn --help")
    p.add_argument("command", choices=["run", "resume", "worker", "report", "repeat"])
    p.add_argument("path", nargs="?", type=Path)
    p.add_argument("--mode", default="home10_eval", choices=list(Mode))
    p.add_argument("--profile", default="lightnav", choices=list(Profile))
    p.add_argument("--episodes", help="e.g. 1,235-238. Repeat defaults to the original set.")
    p.add_argument("--gpus", default=os.getenv("DUPLEX_SIM_GPUS", "0"))
    p.add_argument("--gpu", type=int, default=0)
    p.add_argument("--worker", type=int, default=0)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--arc", type=float, default=0.55)
    p.add_argument("--observer", default="hybrid")
    p.add_argument("--stop-rule", choices=("direct", "staged", "verified"), default="verified")
    p.add_argument("--room-search", action="store_true", help="experimental spatial doorway approach")
    p.add_argument("--script", type=Path)
    p.add_argument(
        "--opening",
        choices=["replace", "append", "interrupt", "monitor", "query", "hold"],
        help="Confirmed lab command applied at the first decision",
    )
    p.add_argument("--text", help="Text for --opening")
    p.add_argument("--third", action="store_true")
    p.add_argument("--name")
    args = p.parse_args()
    if (args.opening or args.text) and (args.command != "run" or not args.opening or args.mode != Mode.LAB):
        p.error("--opening and its --text require run --mode duplex_lab")
    if args.opening and args.opening != "hold" and not (args.text or "").strip():
        p.error("--opening requires --text unless the command is hold")
    if args.command == "worker":
        worker(args.path, args.gpu, parse_numbers(args.episodes), args.worker, args.third)
        return 0
    if args.command == "report":
        print(json.dumps(summarize(args.path), indent=2))
        return 0
    if args.command == "repeat":
        if args.path is None:
            p.error("repeat requires a trusted local Home10 run directory")
        root = repeat_run(
            args.path, run_id=args.name, episodes=parse_numbers(args.episodes) if args.episodes else None
        )
    elif args.command == "resume":
        root = args.path
    else:
        spec = RunSpec(
            mode=args.mode,
            policy_profile=args.profile,
            episode_ids=parse_numbers(args.episodes or "1"),
            seed=args.seed,
            arc_limit_m=args.arc,
            observer=args.observer,
            stop_rule=args.stop_rule,
            room_search=args.room_search,
            interventions=load(args.script) if args.script else [],
            opening=Command(kind=args.opening, text=args.text or "") if args.opening else None,
        )
        root = create_run(spec, run_id=args.name)
    print(root, flush=True)
    return execute(root, [int(g) for g in args.gpus.split(",")], third=args.third)


if __name__ == "__main__":
    sys.exit(main())
