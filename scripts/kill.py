"""Stop the current checkout's services, simulations and their workers on Linux."""

from __future__ import annotations

import argparse
import csv
import errno
import math
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROC = Path("/proc")
# A project shell can be open in any editor. Never use cwd, port, session name,
# process title or a CUDA device number alone as proof of ownership.
SHELLS = {"sh", "bash", "zsh", "dash", "fish"}
LAUNCHERS = {"lightnav-serve", "vllm", "xvinavbench-server", "xvinavbench"}
MODULES = ("evaluation.", "adapters.xvi.", "gateway.", "local400.", "xvi_navbench.", "amphionlive1.")
MARKERS = {b"DUPLEX_JOB_ROOT", b"DUPLEX_ROOT", b"DUPLEX_LOCAL"}


@dataclass(frozen=True)
class Process:
    pid: int
    born: int
    parent: int
    name: str
    role: str = ""

    @property
    def key(self):
        return self.pid, self.born


def identity(path):
    # stat fields 3, 4 and 22. The comm field may contain spaces and ')'.
    fields = (path / "stat").read_bytes().rsplit(b") ", 1)[1].split()
    if fields[0] in (b"Z", b"X"):
        raise ProcessLookupError
    return int(fields[19]), int(fields[1])


def path_in(cwd, arg):
    return Path(os.path.normpath(cwd / arg))


def role(cwd, args, env, gpu):
    """Recognize both tagged jobs and pre-existing, individually started services."""
    name = Path(args[0]).name
    if name.startswith(("tmux", "sshd", "code-server")):
        return ""
    if name.lstrip("-") in SHELLS and (len(args) == 1 or "-i" in args[1:]):
        return ""
    tag = env.get("DUPLEX_JOB_ROOT")
    if tag and Path(tag) != ROOT:
        return ""

    owner = Path(env.get("DUPLEX_ROOT", ""))
    local = Path(env.get("DUPLEX_LOCAL", ""))
    frozen = owner.name == "source" and (ROOT / "artifacts" in owner.parents or ROOT in local.parents)
    if not tag and owner.is_absolute() and owner != ROOT and not frozen:
        return ""
    marked = bool(tag) or owner == ROOT or frozen
    project = cwd == ROOT or (frozen and cwd == owner)
    python = name.startswith(("python", "pypy"))
    entry = args[0]
    if python or name in SHELLS:
        opts = iter(args[1:])
        for opt in opts:
            if opt == "-m" and python:
                module = next(opts, "")
                if project and module.startswith("scripts.") and module != "scripts.kill":
                    return module
                if (project or marked) and module.startswith(MODULES):
                    return module
                if module == "uvicorn" and project and "gateway.app:create_app" in args:
                    return "console"
                break
            if opt in ("-c", "-"):
                break
            if not opt.startswith("-"):
                entry = opt
                break
    path = path_in(cwd, entry)
    if path.parent == ROOT / "scripts" and path.suffix in (".sh", ".py"):
        return "" if path.stem in {"kill", "env"} else path.name
    if marked or project or ROOT / ".local" in path.parents:
        if path.name == "uvicorn" and "gateway.app:create_app" in args:
            return "console"
        if not tag and path.name == "vllm" and "duplex-vision" not in args:
            return ""
        if path.name in LAUNCHERS and (marked or ROOT / ".local" in path.parents):
            return path.name
    if marked:
        if path == ROOT / "adapters/abotn/render_worker.py":
            return "worker"
        # Older workers may outlive their model server and rewrite their argv.
        if name.startswith(("VLLM::", "vllm::")) or path.name in {
            "owner_stream.py",
            "gsplat_rgb_worker.py",
            "kit",
            "isaac-sim",
        }:
            return "worker"
        if python and any(
            x.startswith(
                ("from multiprocessing.spawn import ", "from multiprocessing.resource_tracker import ")
            )
            for x in args[1:]
        ):
            return "multiprocessing"
        if gpu and ROOT / ".local" in Path(args[0]).parents:
            return "CUDA"
    web = ROOT / "web"
    if cwd == web and (
        name in {"npm run dev", "npm run build", "npm test", "vite", "playwright"}
        or (
            name == "node"
            and len(args) > 1
            and Path(args[1]).name in {"vite", "vite.js", "playwright", "capture.mjs"}
        )
    ):
        return "web"
    return "DuplexNav" if tag else ""


def snapshot(gpus):
    procs = {}
    for p in PROC.iterdir():
        if not p.name.isdecimal() or int(p.name) <= 1:
            continue
        try:
            if p.stat().st_uid != os.geteuid():
                continue
            born, parent = identity(p)
            args = os.fsdecode((p / "cmdline").read_bytes()).rstrip("\0").split("\0")
            if not args[0]:
                continue
            cwd = Path(os.readlink(p / "cwd"))
            env = {}
            for item in (p / "environ").read_bytes().split(b"\0"):
                key, _, val = item.partition(b"=")
                if key in MARKERS:
                    env[key.decode()] = os.fsdecode(val)
            pid = int(p.name)
            name = (p / "comm").read_text(errors="replace").strip()
            procs[pid] = Process(pid, born, parent, name, role(cwd, args, env, pid in gpus))
        except (OSError, ValueError, IndexError):
            # Exited mid-read or inaccessible to this user.
            continue
    return procs


def select(procs, tracked, caller):
    """Include setsid children and retain their original identity after reparenting."""
    protected = {1}
    while caller in procs and caller not in protected:
        protected.add(caller)
        caller = procs[caller].parent
    eligible = {pid: p for pid, p in procs.items() if pid not in protected}
    found = {pid: p for pid, p in eligible.items() if p.role or p.key in tracked}
    while True:
        children = {pid: p for pid, p in eligible.items() if pid not in found and p.parent in found}
        if not children:
            return found
        found.update(children)


def gpu_usage():
    """Optional attribution for the preview and verification. Never reset a device."""

    def query(kind, fields):
        out = subprocess.run(
            ["nvidia-smi", f"--query-{kind}={fields}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=4,
            check=True,
        )
        return csv.reader(out.stdout.splitlines(), skipinitialspace=True)

    try:
        devices = {uuid: index for index, uuid in query("gpu", "index,uuid")}
        usage = {}
        for pid, uuid, mib in query("compute-apps", "pid,gpu_uuid,used_memory"):
            usage.setdefault(int(pid), []).append(f"GPU {devices.get(uuid, uuid)} · {mib} MiB")
        return usage
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def send(p, sig):
    """Recheck process birth time. Prefer pidfds to close the PID reuse race."""
    fd = None
    try:
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            try:
                fd = os.pidfd_open(p.pid)
            except OSError as error:
                if error.errno != errno.ENOSYS:
                    raise
        if identity(PROC / str(p.pid))[0] != p.born:
            return
        if fd is None:
            os.kill(p.pid, sig)
        else:
            signal.pidfd_send_signal(fd, sig)
    except (ProcessLookupError, FileNotFoundError):
        pass
    finally:
        if fd is not None:
            os.close(fd)


def display(targets, gpus):
    print(f"DuplexNav · {ROOT}")
    print(f"{'PID':>8}  {'PPID':>8}  {'进程':<16} {'来源':<24} 显存")
    for p in sorted(targets.values(), key=lambda proc: proc.pid):
        usage = ", ".join((gpus or {}).get(p.pid, []))
        print(f"{p.pid:8}  {p.parent:8}  {p.name:<18} {p.role or '子进程':<26} {usage}".rstrip())
    if gpus is None:
        print("无法读取 nvidia-smi，仅核对进程。")
    print(f"共匹配 {len(targets)} 个进程。", flush=True)


def shutdown(targets, gpus, timeout):
    # Let the SDK runner cancel its own workers and finish its report. Detached
    # children receive TERM as soon as their parent exits. Force is bounded.
    tracked, sent = set(), set()
    if timeout:
        print(f"发送 SIGTERM，最多等待 {timeout:g} 秒。", flush=True)
    until = time.monotonic() + timeout
    forced = False
    while targets:
        now = time.monotonic()
        if now >= until and not forced:
            print("发送 SIGKILL，清理剩余进程。", flush=True)
            forced, until = True, now + 5
            sent.clear()
        if forced and now >= until:
            break
        for p in targets.values():
            tracked.add(p.key)
            if p.key in sent or (not forced and p.parent in targets):
                continue
            try:
                send(p, signal.SIGKILL if forced else signal.SIGTERM)
            except OSError as error:
                print(f"无法停止 PID {p.pid} · {error}", file=sys.stderr)
            sent.add(p.key)
        time.sleep(0.25)
        targets = select(snapshot(gpus or {}), tracked, os.getpid())
    if targets:
        print("仍在运行的项目 PID", *sorted(targets), file=sys.stderr)
        return 1
    print("项目进程已退出。")
    if gpus is not None:
        until = time.monotonic() + 5
        while True:
            current = gpu_usage()
            if current is None:
                print("无法复核 GPU 占用。", file=sys.stderr)
                break
            left = {pid for pid, _ in tracked} & current.keys()
            if not left:
                print("nvidia-smi 未发现已停止进程的 GPU 占用。")
                break
            if time.monotonic() >= until:
                print("以下 PID 仍有 GPU 占用", *sorted(left), file=sys.stderr)
                return 1
            time.sleep(0.4)
    return 0


def main():
    parser = argparse.ArgumentParser(
        prog="scripts/kill.sh", description="停止本目录的 DuplexNav 进程并核对 GPU 释放情况。"
    )
    parser.add_argument("--dry-run", action="store_true", help="仅列出目标，不发信号")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--timeout", type=float, default=30, metavar="SECONDS", help="正常退出等待秒数，默认 30"
    )
    mode.add_argument("--force", action="store_true", help="跳过正常退出，直接发送 SIGKILL")
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout < 0:
        parser.error("--timeout 必须是非负有限数")
    if not PROC.joinpath("self/stat").exists():
        parser.error("需要 Linux /proc")
    gpus = gpu_usage()
    targets = select(snapshot(gpus or {}), set(), os.getpid())
    display(targets, gpus)
    if args.dry_run:
        print("仅预览，未发送停止信号。")
        return 0
    return shutdown(targets, gpus, 0 if args.force else args.timeout) if targets else 0


if __name__ == "__main__":
    sys.exit(main())
