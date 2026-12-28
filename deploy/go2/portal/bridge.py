"""Mac-only transport. The GPU retains its console key. No navigation actions here."""

import contextlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import shlex
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HOSTS = ROOT / "deploy/go2/hosts.local"
GATEWAY = 7861
ORIN = 'cd "$HOME/.local/share/duplexnav-go2" && exec bash orin.sh portal'
# Authenticate at the remote loopback endpoint and prove that the Mac forward
# reaches this exact console. Only a revocable session crosses SSH.
LOGIN = """
import asyncio, os, sys, uuid, json
from pathlib import Path
import httpx
from gateway.local_client import verify_instance
from gateway.access import COOKIE, instance_proof
async def run():
    headers = {"X-Duplex-Client":"cli", "X-Duplex-Tab":uuid.uuid4().hex}
    async with httpx.AsyncClient(base_url="http://127.0.0.1:7861/v1/", trust_env=False, headers=headers) as api:
        key = await verify_instance(api, Path(os.environ["DUPLEX_LOCAL"]))
        (await api.post("login",json={"key":key})).raise_for_status()
        print("Portal login", json.dumps([instance_proof(key.encode(),sys.argv[1]), api.cookies[COOKIE]]),flush=True)
asyncio.run(run())
"""
GPU = """set -e
pid=$(pgrep -fo '[u]vicorn gateway')
cd "$(readlink /proc/$pid/cwd)"
source scripts/env.sh
"$DUPLEX_LOCAL/envs/core/bin/python" -c """ + shlex.quote(LOGIN)


class Problem(Exception):
    """Operator-facing error. Do not forward arbitrary SSH output or tracebacks."""


def endpoint(value):
    if not isinstance(value, str) or len(value) > 180:
        raise Problem("SSH 地址格式错误")
    value = value.strip().removeprefix("ssh://")
    match = re.fullmatch(
        r"(?:[a-zA-Z_0-9][\w.-]*@)?[a-zA-Z0-9_][\w.-]*(?::([1-9]\d{0,4}))?", value, re.ASCII
    )
    if not match or int(match[1] or 22) > 65535:
        raise Problem("请使用 SSH 别名或 用户名@主机:端口")
    return ("ssh://" if match[1] else "") + value


def defaults():
    lines = HOSTS.read_text().splitlines() if HOSTS.exists() else []
    gpu, robot = lines[:2] if len(lines) >= 2 else ("root@localhost:2223", "")
    return {"gpu": gpu.removeprefix("ssh://"), "robot": robot.removeprefix("ssh://")}


def gateway(path, *, cookie="", challenge="", pair=False, port=GATEWAY):
    headers = {"X-Duplex-Client": "cli", "X-Duplex-Tab": secrets.token_hex(16)}
    if cookie:
        headers["Cookie"] = "duplex_session=" + cookie
    if challenge:
        headers["X-Duplex-Challenge"] = challenge
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=4)) as conn:
        body = None
        if pair:
            headers["Content-Type"] = "application/json"
            body = '{"op":"pair"}'
        conn.request("POST" if pair else "GET", "/v1/" + path, body, headers)
        r = conn.getresponse()
        if challenge:
            return r.getheader("X-Duplex-Proof", "") if r.status == 401 else ""
        if r.status == 409:
            raise Problem("7861 已有设备连接，请先在导航页断开原设备。")
        if r.status != 200:
            raise Problem(f"7861 返回 HTTP {r.status}，请检查网关后重新连接。")
        return json.loads(r.read(2_000_000))


def port_in_use():
    with contextlib.closing(socket.socket()) as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", GATEWAY)) == 0


def private_port():
    # OpenSSH binds this port next. ExitOnForwardFailure makes a bind race fatal.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def robot_route(host):
    """Identify the selected local interface without sending packets or resolving aliases."""
    addr = endpoint(host).removeprefix("ssh://").split("@")[-1].split(":")[0]
    try:
        ipaddress.IPv4Address(addr)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((addr, 22))
            return f"Mac {sock.getsockname()[0]} → Go2 {addr}"
    except (ValueError, OSError):
        return "Go2 " + host


@contextlib.contextmanager
def askpass(password):
    """One password prompt only. The pipe lives in a private directory, no secret on disk."""
    env = dict(os.environ, LANG="C", LC_ALL="C")
    if not password:
        yield env
        return
    with tempfile.TemporaryDirectory(prefix="duplex-ssh-") as folder:
        helper = Path(folder) / "prompt"
        helper.write_text(
            '#!/bin/sh\ncase "$1" in *[Pp]assword*) exec /usr/bin/head -n 1 "$0.pipe";; *) exit 1;; esac\n'
        )
        helper.chmod(0o700)
        pipe = Path(str(helper) + ".pipe")
        os.mkfifo(pipe, mode=0o600)
        # A bounded write, followed by a single bounded read by askpass.
        fd = os.open(pipe, os.O_RDWR | os.O_NONBLOCK)
        try:
            os.write(fd, password.encode() + b"\n")
            env.update(SSH_ASKPASS=str(helper), SSH_ASKPASS_REQUIRE="force", DISPLAY="duplex:0")
            yield env
        finally:
            os.close(fd)


class Tunnel:
    def __init__(self, host, password, forward, command, label):
        self.label = label
        self.condition = threading.Condition()
        self.error = None
        self.login = None
        self.paired = ""
        self.avoidance = ""
        self.ready = False
        self.process = None
        args = [
            "/usr/bin/ssh",
            "-T",
            "-oStrictHostKeyChecking=yes",
            "-oForwardAgent=no",
            "-oControlPath=none",
            "-oExitOnForwardFailure=yes",
            "-oConnectTimeout=7",
            "-oServerAliveInterval=4",
            "-oServerAliveCountMax=2",
            "-oNumberOfPasswordPrompts=1",
            "-oPreferredAuthentications=publickey,password" if password else "-oBatchMode=yes",
            *forward,
            endpoint(host),
            command,
        ]
        try:
            with askpass(password) as env:
                self.process = subprocess.Popen(
                    args,
                    start_new_session=True,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                    bufsize=1,
                )
                threading.Thread(target=self._read, daemon=True).start()
                self.wait("ready", 26)
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.process.stdout:
                line = line.strip()
                with self.condition:
                    if line.startswith("Portal login "):
                        self.login = json.loads(line[13:])
                        self.ready = True
                    elif line == "Portal ready":
                        self.ready = True
                    elif re.fullmatch(r"Paired: [0-9a-f]{32} live", line):
                        self.paired = line.split()[1]
                    elif line in {"Avoidance: off", "Avoidance: on", "Avoidance: unavailable"}:
                        self.avoidance = line.split()[1]
                    for key, reason in (
                        ("Permission denied", "SSH 登录失败，请检查用户名、密码或密钥。"),
                        ("Host key verification failed", "请先在 Mac 终端核实 SSH 主机指纹。"),
                        ("forwarding failed", "端口转发失败，请检查 17861 是否被占用。"),
                        ("Address already in use", "转发端口已占用。"),
                        ("No route to host", "无法到达主机，请检查 Wi-Fi 和 VPN。"),
                        ("timed out", "SSH 连接超时。"),
                        ("Connection refused", "连接被拒绝，请检查 SSH 端口。"),
                        ("GetImageSample failed", "前视相机取帧失败，检查机身视频服务。"),
                        ("No module named", "缺少运行依赖，请检查部署版本。"),
                        ("Local interlock latched: link", REASONS["link"]),
                        ("Local interlock latched: expired", REASONS["expired"]),
                        ("Local interlock latched", "机载保护已锁定，请现场确认停稳并检查设备。"),
                    ):
                        if key in line:
                            self.error = self.label + " · " + reason
                            break
                    self.condition.notify_all()
        finally:
            with self.condition:
                self.error = self.error or self.label + " · 进程已退出，请检查服务、版本和已有连接。"
                self.condition.notify_all()

    def wait(self, field, timeout):
        with self.condition:
            self.condition.wait_for(lambda: self.error or getattr(self, field), timeout)
            if self.error or not getattr(self, field):
                raise Problem(self.error or self.label + " · 等待响应超时。")

    def send(self, text):
        self.process.stdin.write(text + "\n")
        self.process.stdin.flush()

    def close(self):
        p = self.process
        if not p:
            return
        with contextlib.suppress(OSError):
            p.stdin.close()
        try:
            p.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        p.stdout.close()


REASONS = {
    "camera": "正在等待前视相机",
    "posture": "等待机身控制器确认当前姿态和模式",
    "state": "等待新鲜的运动状态",
    "avoidance": "等待机身确认避障状态",
    "avoidance_off": "机身避障已关闭，运动输出已锁定",
    "avoidance_unknown": "机身避障状态未确认，运动输出已锁定",
    "link": "机载通信中断，请确认停稳并检查 Wi-Fi 和 GPU 隧道。",
    "trajectory": "轨迹异常",
    "expired": "轨迹源帧已过期或不可用，已停止执行。请检查相机和轨迹往返延迟。",
    "sdk": "运动服务异常",
}


def assess(s, device_id, switch):
    if not s.get("id") and s.get("events"):
        # The gateway can receive the trip before SSH stdout reaches the Mac.
        reason = s["events"][0]["text"]
        for code in ("expired", "link"):
            if reason == "Orin 保护锁定 · " + code:
                raise Problem("Go2 · " + REASONS[code])
    if s.get("id") != device_id or (s.get("device") or {}).get("mode") != "live":
        raise Problem("当前实机配对已断开或被替换。")
    t = s.get("telemetry") or {}
    info = dict(
        fps=s.get("fps"),
        seq=s.get("seq"),
        rtt=s.get("rtt"),
        avoidance=switch,
        block=t.get("trip") or t.get("block"),
        busy=bool(s.get("policy")),
    )
    if t.get("block") in {"trajectory", "expired"} and t.get("trip"):
        detail = REASONS.get(t["trip"], t["trip"])
        return dict(
            info,
            phase="ready",
            block=t["block"],
            message=f"{detail} · 运动已锁定。可查看画面，确认停稳后断开并重新配对。",
        )
    if t.get("trip"):
        raise Problem("机载保护已锁定 · " + REASONS.get(t["trip"], "请核对设备状态"))
    if not t or s.get("age") is None or s["age"] >= 750 or not s["seq"]:
        return dict(info, phase="waiting", message="已配对，等待最新画面")
    # Access to the workspace depends on a fresh live session. The Orin
    # independently authorizes motor output and reports its block unchanged.
    if switch != "on" or t.get("block") != "":
        reason = REASONS.get(info["block"], "运动输出已锁定")
        if info["block"] == "avoidance":
            reason = REASONS["avoidance_off" if switch == "off" else "avoidance_unknown"]
        return dict(info, phase="ready", message="实机已连接 · " + reason)
    return dict(info, phase="ready", message="实机已接入，导航任务由 7861 页面单独确认。")


def validate(data):
    if not isinstance(data, dict):
        raise Problem("连接参数格式错误")
    for name in ("gpu", "robot"):
        endpoint(data.get(name))
        password = data.get(name + "Password", "")
        if not isinstance(password, str) or len(password) > 256 or any(c in password for c in "\n\r\0"):
            raise Problem("密码格式错误")
    if data.get("forward", "auto") not in ("auto", "existing", "new"):
        raise Problem("转发方式不支持")


class Session:
    edge_port = GATEWAY
    browser_port = GATEWAY

    def __init__(self, data):
        validate(data)
        self.info = dict(phase="gpu", message="正在验证 GPU 与导航服务")
        self.hosts = {name: data[name] for name in ("gpu", "robot")}
        self.cancel = threading.Event()
        self.enable = threading.Event()
        self.finished = threading.Event()
        self.lock = threading.Lock()
        self.checked = 0.0
        self.cookie = ""
        self.device_id = ""
        self.challenge = secrets.token_hex(24)
        self.proof = ""
        self.thread = threading.Thread(target=self.run, args=(data,), daemon=True)
        self.thread.start()

    def update(self, **info):
        with self.lock:
            self.info.update(info)
            self.checked = time.monotonic()

    def snapshot(self):
        with self.lock:
            info = dict(self.info, **self.hosts)
            if info["phase"] in ("idle", "error"):
                return dict(phase=info["phase"], message=info["message"], **self.hosts)
            if info["phase"] == "ready" and time.monotonic() - self.checked > 2.5:
                info.update(phase="waiting", message="正在复核连接")
            return info

    def verify(self, port=None):
        proof = gateway("health", challenge=self.challenge, port=port or self.edge_port)
        if not proof or not secrets.compare_digest(proof, self.proof):
            raise Problem("Mac 转发未指向所选 GPU，请检查端口转发。")

    def verify_routes(self):
        self.verify()
        if self.browser_port != self.edge_port:
            self.verify(self.browser_port)

    def edge(self, path, *, pair=False):
        return gateway(path, cookie=self.cookie, port=self.edge_port, pair=pair)

    def enter(self):
        if self.snapshot()["phase"] != "ready" or self.cancel.is_set():
            raise Problem("设备状态有变化，请等待连接完成。")
        self.verify_routes()
        state = gateway("go2", cookie=self.cookie, port=self.browser_port)
        if assess(state, self.device_id, self.snapshot().get("avoidance"))["phase"] != "ready":
            raise Problem("设备状态有变化，请等待连接完成。")
        return self.cookie

    def close(self):
        self.cancel.set()
        self.update(phase="closing", message="正在释放连接")

    def poll_device(self, robot, check_health):
        # Only retry an idempotent background read on an idle, locked session.
        # Never repeat a pairing, setting change or navigation operation.
        prev = self.snapshot()
        retry = prev.get("block") and not prev.get("busy", True) and prev["phase"] == "ready"
        for attempt in range(2):
            try:
                if check_health or attempt:
                    self.verify()
                if check_health and not self.edge("health")["services"].get("nav"):
                    raise Problem("远程导航服务已离线。")
                return assess(self.edge("go2"), robot.paired, robot.avoidance)
            except (OSError, http.client.HTTPException) as exc:
                self.enable.clear()
                if not retry or attempt or robot.error:
                    raise Problem(robot.error or "7861 状态查询失败，请检查 Mac 到 GPU 的转发。") from exc
                self.update(phase="waiting", message="状态查询超时，正在复核原连接")
                if self.cancel.wait(0.3):
                    raise Problem("连接已取消") from exc

    def run(self, data):
        gpu = robot = None
        error = None
        try:
            reuse = port_in_use()
            mode = data.get("forward", "auto")
            if mode == "existing" and not reuse:
                raise Problem("未检测到 7861 转发。可改为自动建立。")
            if mode == "new" and reuse:
                raise Problem("7861 已占用，请选自动或复用现有转发。")
            # Keep Orin traffic off an existing IDE tunnel. The portal already
            # owns a separate SSH connection to the GPU for authentication.
            self.edge_port = private_port() if reuse else GATEWAY
            # Never put video on the IDE's SSH connection unless the user
            # explicitly chose to reuse that browser forward.
            self.browser_port = GATEWAY if mode == "existing" else self.edge_port
            forward = ["-L", f"127.0.0.1:{self.edge_port}:127.0.0.1:{GATEWAY}"]
            gpu = Tunnel(
                data["gpu"],
                data.pop("gpuPassword", ""),
                forward,
                GPU + " " + self.challenge + "\nexec cat >/dev/null",
                "GPU",
            )
            self.proof, self.cookie = gpu.login
            if not re.fullmatch(r"[a-zA-Z0-9_.-]{24,140}", self.cookie):
                raise Problem("GPU 返回的会话格式不正确。")
            self.verify_routes()
            if not self.edge("health")["services"].get("nav"):
                raise Problem("GPU 网关在线，LightNav 服务尚未就绪。")
            if self.edge("go2")["device"]:
                raise Problem("7861 已有设备连接，请先在导航页断开原设备。")
            if self.cancel.is_set():
                return
            self.update(
                phase="robot",
                message="正在连接 Go2 并启动实机客户端",
                reuse=mode == "existing",
                dedicated=self.browser_port != GATEWAY,
            )
            robot = Tunnel(
                data["robot"],
                data.pop("robotPassword", ""),
                ["-R", f"127.0.0.1:17861:127.0.0.1:{self.edge_port}"],
                ORIN,
                "Go2",
            )
            if self.cancel.is_set():
                return
            self.update(phase="pair", message="正在配对 Orin 与工作台")
            self.verify()
            code = self.edge("go2/action", pair=True)["code"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]{32}", code):
                raise Problem("一次性配对码格式异常。")
            robot.send(code)
            robot.wait("paired", 12)
            self.device_id = robot.paired
            enable_until = 0.0
            last_health = time.monotonic()
            while not self.cancel.is_set():
                if robot.error or gpu.error:
                    raise Problem(robot.error or gpu.error)
                now = time.monotonic()
                check_health = now - last_health > 10
                info = self.poll_device(robot, check_health)
                if check_health:
                    last_health = now
                if self.enable.is_set():
                    self.enable.clear()
                    if info["phase"] == "ready" and info["avoidance"] == "off" and not info["busy"]:
                        robot.send("enable-avoidance")
                        enable_until = time.monotonic() + 2.0
                if info["avoidance"] == "on":
                    enable_until = 0.0
                elif enable_until and info["avoidance"] == "off":
                    if time.monotonic() < enable_until:
                        info.update(message="正在复核机身避障状态")
                    else:
                        info.update(message="机身未确认开启，请确认 Go2 静止且未运行任务。")
                if self.cancel.is_set():
                    break
                self.update(**info)
                self.cancel.wait(0.65)
        except Problem as exc:
            error = str(exc)
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            error = "通信中断或响应无效，请检查 SSH、7861 转发和机身网络。"
        finally:
            data.clear()
            self.cookie = ""
            self.update(phase="closing", message="正在释放连接")
            for process in (robot, gpu):
                if process:
                    process.close()
            if self.cancel.is_set():
                self.update(phase="idle", message="连接已释放")
            else:
                self.update(phase="error", message=error or "连接意外中断")
            self.finished.set()
