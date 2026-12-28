"""Loopback-only launcher. Browser actions never start, resume or replace a navigation task."""

import contextlib
import http.client
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if __package__:
    from .bridge import GATEWAY, ROOT, Problem, Session, defaults, port_in_use, robot_route
else:
    from bridge import GATEWAY, ROOT, Problem, Session, defaults, port_in_use, robot_route

HERE = Path(__file__).resolve().parent
LOCAL = ROOT / ".local/go2-portal"
PORT = 7862
HOST = f"127.0.0.1:{PORT}"
ORIGIN = "http://" + HOST
NAV = "http://127.0.0.1:7861/#page=go2"
FILES = {
    "/": (HERE / "index.html", "text/html"),
    "/portal.css": (HERE / "portal.css", "text/css"),
    "/portal.js": (HERE / "portal.js", "application/javascript"),
    "/logo.svg": (ROOT / "web/public/logo.svg", "image/svg+xml"),
}


class Portal(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", PORT), Handler)
        self.key = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.session = None

    def action(self, op, body):
        with self.lock:
            s = self.session
            if op == "connect":
                if s and not s.finished.is_set():
                    raise Problem("当前连接尚未释放。")
                self.session = s = Session(body)
            elif op == "disconnect" and s and not s.finished.is_set():
                s.close()
            elif op == "enable-avoidance":
                state = s.snapshot() if s else {}
                if (
                    state.get("phase") != "ready"
                    or state.get("avoidance") != "off"
                    or state.get("busy")
                    or body.get("confirm") is not True
                ):
                    raise Problem("请在机身静止且开关关闭时确认开启。")
                s.enable.set()
            elif op == "enter":
                if not s:
                    raise Problem("请先连接。")
                cookie = s.enter()
                url = NAV if s.browser_port == GATEWAY else f"http://127.0.0.1:{s.browser_port}/#page=go2"
                return {"url": url}, "duplex_session=" + cookie + "; Path=/; HttpOnly; SameSite=Strict"
            elif op not in {"state", "disconnect"}:
                raise Problem("未知操作")
            info = s.snapshot() if s else dict(phase="idle", message="准备连接", **defaults())
            if info["phase"] in ("idle", "error"):
                info["port"] = port_in_use()
                if info.get("robot"):
                    info["route"] = robot_route(info["robot"])
            return info, None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def reply(self, status, item, cookie=None, mime="application/json"):
        payload = item if isinstance(item, bytes) else json.dumps(item).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'",
        )
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(payload)

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.reply(403, {})
        if self.path == "/identity":
            import hashlib

            return self.reply(200, {"id": hashlib.sha256(self.server.key.encode()).hexdigest()})
        if self.path not in FILES:
            return self.reply(404, {})
        path, mime = FILES[self.path]
        self.reply(200, path.read_bytes(), mime=mime)

    def do_POST(self):
        if (
            self.headers.get("Host") != HOST
            or self.headers.get("Origin") != ORIGIN
            or self.headers.get("X-Duplex-Portal") != "1"
            or not self.path.startswith("/portal-api/")
            or self.headers.get_content_type() != "application/json"
        ):
            return self.reply(403, {})
        op = self.path.split("/")[-1]
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 4096:
                return self.reply(413, {})
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                return self.reply(400, {})
            auth = SimpleCookie(self.headers.get("Cookie", ""))
            key = auth["go2_portal"].value if "go2_portal" in auth else ""
            if op == "unlock":
                key = data.get("key", "")
            if not isinstance(key, str) or not secrets.compare_digest(self.server.key, key):
                return self.reply(401, {"error": "请双击项目里的 Go2.command，在此浏览器打开本机入口。"})
            if op == "unlock":
                return self.reply(
                    200, {}, "go2_portal=" + key + "; Path=/portal-api; HttpOnly; SameSite=Strict"
                )
            result, cookie = self.server.action(op, data)
            self.reply(200, result, cookie)
        except Problem as exc:
            self.reply(409, {"error": str(exc)})
        except (ValueError, TypeError, OSError, http.client.HTTPException):
            self.reply(400, {"error": "请求无效或连接已中断，请检查本机转发。"})


def serve():
    os.umask(0o077)
    LOCAL.mkdir(parents=True, exist_ok=True)
    with Portal() as server:
        key_file = LOCAL / "key"
        key_file.write_text(server.key)
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            key_file.unlink(missing_ok=True)
            if server.session:
                server.session.close()
                server.session.finished.wait(5)


def running():
    import hashlib

    try:
        key = (LOCAL / "key").read_text()
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", PORT, timeout=1)) as conn:
            conn.request("GET", "/identity")
            if (
                json.loads(conn.getresponse().read(256)).get("id")
                == hashlib.sha256(key.encode()).hexdigest()
            ):
                return key
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        pass
    return None


def launch():
    key = running()
    if not key:
        child = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--serve"],
            cwd=ROOT,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(50):
            time.sleep(0.1)
            key = running()
            if key or child.poll() is not None:
                break
    if not key:
        raise SystemExit("无法启动本地入口，请检查 7862 端口。")
    print("DuplexNav · " + ORIGIN)
    subprocess.run(["/usr/bin/open", ORIGIN + "/#" + key], check=True)


if __name__ == "__main__":
    serve() if sys.argv[1:] == ["--serve"] else launch()
