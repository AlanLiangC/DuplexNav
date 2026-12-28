"""Shutdown tests only signal disposable jobs in a separate temporary checkout."""

import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts import kill

ROOT = kill.ROOT
ENV = {"DUPLEX_ROOT": str(ROOT), "DUPLEX_LOCAL": str(ROOT / ".local")}


@pytest.mark.parametrize(
    "argv",
    [
        ["python", "-m", "uvicorn", "gateway.app:create_app", "--factory"],
        [
            str(ROOT / ".local/envs/infer/bin/python"),
            "/env/bin/vllm",
            "serve",
            "--served-model-name",
            "duplex-vision",
        ],
        ["python3", "/env/bin/lightnav-serve"],
        ["python", "-u", "-m", "amphionlive1.batched_server"],
        ["python", "-u", "scripts/recognizer.py"],
        ["python", "-u", "scripts/geometry.py"],
        ["python", "-u", "-m", "evaluation.runner", "resume", "run"],
        ["bash", "scripts/stopping.sh"],
        ["VLLM::Worker_TP1"],
        ["python", "-s", "-c", "from multiprocessing.resource_tracker import main;main(76)"],
    ],
)
def test_existing_servers_and_manual_launches(argv):
    assert kill.role(ROOT, argv, ENV, False)
    sibling = ROOT.with_name(ROOT.name + "-other")
    assert not kill.role(sibling, argv, {"DUPLEX_ROOT": str(sibling)}, True)


def test_abotn_renderer_is_owned_by_entrypoint_and_project(tmp_path):
    worker = ROOT / "adapters/abotn/render_worker.py"
    args = ["python3.12", "-u", str(worker), "4"]
    assert kill.role(tmp_path, args, {"DUPLEX_JOB_ROOT": str(ROOT)}, True) == "worker"
    assert not kill.role(tmp_path, args, {}, True)
    assert not kill.role(tmp_path, ["python3.12", str(tmp_path / worker.name)], ENV, True)


def test_frozen_worker_and_tagged_orphan():
    source = ROOT / "artifacts/runs/home10_eval/example/source"
    assert kill.role(
        source, ["python", "-m", "adapters.xvi.worker"], dict(ENV, DUPLEX_ROOT=str(source)), False
    )
    assert kill.role(Path("/"), ["renamed"], {"DUPLEX_JOB_ROOT": str(ROOT)}, False)
    assert not kill.role(ROOT, ["renamed"], {"DUPLEX_JOB_ROOT": str(ROOT.parent)}, True)
    assert kill.role(ROOT / "web", ["node", "node_modules/.bin/vite"], {}, False)


@pytest.mark.parametrize(
    "argv",
    [
        ["bash", "-i"],
        ["tmux: server"],
        ["zsh", "-c", "grep scripts/geometry.py /tmp/debug"],
        ["code-server", str(ROOT)],
        ["node", "/other/vscode-server/main.js"],
        ["python", "-c", "print('scripts/geometry.py')"],
        ["python", "scripts/kill.py", "--dry-run"],
        ["uvicorn", "other.app:app"],
        ["vllm", "serve", "another_model"],
        ["/opt/env/bin/python", "/other/train.py"],
        ["nvidia-smi"],
    ],
)
def test_cwd_port_and_gpu_usage_are_not_sufficient(argv):
    assert not kill.role(ROOT, argv, ENV, True)


def test_ancestry_and_pid_reuse():
    procs = {
        4: kill.Process(4, 30, 1, "service", "console"),
        5: kill.Process(5, 31, 4, "worker"),
        6: kill.Process(6, 32, 5, "child"),
        7: kill.Process(7, 33, 1, "shell", "launcher"),
        8: kill.Process(8, 34, 7, "caller"),
        9: kill.Process(9, 35, 1, "other"),
    }
    targets = kill.select(procs, set(), 8)
    assert set(targets) == {4, 5, 6}
    tracked = {p.key for p in targets.values()}
    assert not kill.select({4: kill.Process(4, 40, 1, "unrelated")}, tracked, 8)
    assert 6 in kill.select({6: kill.Process(6, 32, 1, "child")}, tracked, 8)


def test_reused_pid_is_rechecked_before_signal(monkeypatch):
    fake = kill.Process(os.getpid(), -1, 1, "not-the-original-process")
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("used stale PID"))
    monkeypatch.setattr(
        signal, "pidfd_send_signal", lambda *a: pytest.fail("used stale pidfd"), raising=False
    )
    kill.send(fake, 0)


def test_no_nvidia_cli(monkeypatch):
    def unavailable(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(subprocess, "run", unavailable)
    assert kill.gpu_usage() is None


@pytest.mark.parametrize(
    ("args", "expected"),
    [(("--timeout", "0.6"), signal.SIGTERM), (("--force",), signal.SIGKILL)],
)
def test_kill_is_scoped_and_handles_detached_child(tmp_path, args, expected):
    root = tmp_path / "temporary project"
    folder = root / "scripts"
    folder.mkdir(parents=True)
    for file in ("kill.sh", "kill.py"):
        shutil.copy2(ROOT / "scripts" / file, folder)
    # No GPU needed. The simulated driver sees an unrelated GPU user as well.
    (folder / "nvidia-smi").write_text(
        '#!/bin/sh\ncase "$1" in\n'
        ' --query-gpu=*) echo "0, GPU-test";;\n'
        ' *) echo "$OTHER, GPU-test, 1200";;\nesac\n'
    )
    (folder / "nvidia-smi").chmod(0o700)
    (folder / "geometry.py").write_text(
        "import os,subprocess,sys,time\n"
        "code = 'import os,time,signal,pathlib;signal.signal(signal.SIGTERM,signal.SIG_IGN);"
        'pathlib.Path("ready").write_text(str(os.getpid()));time.sleep(30)\'\n'
        "subprocess.Popen([sys.executable, '-c', code], start_new_session=True, env={})\n"
        "time.sleep(30)\n"
    )
    env = {"PATH": str(folder) + os.pathsep + os.environ["PATH"], "DUPLEX_ROOT": str(root)}
    other = subprocess.Popen(["sleep", "30"], cwd=root, env=env)
    parent = subprocess.Popen([sys.executable, "scripts/geometry.py"], cwd=root, env=env)
    child = None

    def invoke(*args):
        return subprocess.run(
            [str(folder / "kill.sh"), *args],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            check=True,
            timeout=10,
            env=dict(env, OTHER=str(other.pid)),
        ).stdout

    try:
        until = time.monotonic() + 5
        while time.monotonic() < until:
            if (root / "ready").exists() and (data := (root / "ready").read_text()):
                child = int(data)
                break
            time.sleep(0.03)
        assert child
        preview = invoke("--dry-run")
        assert set(map(int, re.findall(r"(?m)^ *(\d+) +\d+", preview))) == {parent.pid, child}
        assert parent.poll() is None and other.poll() is None
        outcome = invoke(*args)
        assert parent.wait(timeout=2) == -expected and "SIGKILL" in outcome
        assert other.poll() is None
        with pytest.raises((FileNotFoundError, ProcessLookupError)):
            kill.identity(Path("/proc") / str(child))
        assert "共匹配 0" in invoke("--dry-run")
    finally:
        for proc in [parent, other]:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
