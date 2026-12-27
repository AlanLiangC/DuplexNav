"""Same-origin access, short sessions and one renewable controller per run."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.requests import HTTPConnection

COOKIE = "duplex_session"
TAB = re.compile(r"^[a-zA-Z0-9_-]{12,80}$")
TTL = 8 * 3600
LEASE_SECONDS = 12


def secret(path: Path) -> str:
    path.parent.mkdir(exist_ok=True, parents=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32) + "\n")
    key = path.read_text().strip()
    if len(key) < 24 or not key.isascii():
        raise ValueError("Use a random ASCII access key of at least 24 characters")
    return key


def same_origin(request: HTTPConnection, *, required=False) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return not required
    upstream = os.getenv("DUPLEX_PUBLIC_ORIGIN", "").rstrip("/")
    if upstream:
        return origin == upstream
    url = urlsplit(origin)
    scheme = "https" if request.url.scheme in {"https", "wss"} else "http"
    return url.scheme == scheme and url.netloc == request.headers.get("host") and not url.path


def instance_proof(key: bytes, nonce: str) -> str:
    """A loopback client checks the intended deployment before transmitting a login."""
    if not re.fullmatch(r"[a-f0-9]{48}", nonce):
        return ""
    return hmac.digest(key, b"console-proof-v1\0" + nonce.encode("ascii"), "sha256").hex()


class Access:
    def __init__(self, key: str):
        self.key = key.encode()
        self.failures = defaultdict(deque)
        self.revoked = {}

    def sign(self, value: str):
        digest = hmac.new(self.key, b"session-v1\0" + value.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode().rstrip("=")

    def login(self, address: str, key: str):
        failed = self.failures[address]
        now = time.time()
        while failed and failed[0] < now - 60:
            failed.popleft()
        if len(failed) >= 8:
            raise HTTPException(429, "登录尝试过于频繁，请稍后重试")
        if not secrets.compare_digest(key.encode(), self.key):
            failed.append(now)
            raise HTTPException(401, "访问密钥不正确")
        failed.clear()
        uid = secrets.token_urlsafe(18)
        text = f"{uid}.{int(now) + TTL}"
        return text + "." + self.sign(text)

    def verify(self, cookie: str | None):
        if not cookie or len(cookie) > 140 or not cookie.isascii():
            return None
        try:
            uid, expiry, sig = cookie.split(".")
            if not hmac.compare_digest(sig, self.sign(uid + "." + expiry)):
                return None
            if int(expiry) <= time.time() or uid in self.revoked:
                return None
            return uid
        except ValueError:
            return None

    def logout(self, cookie: str):
        uid = self.verify(cookie)
        if uid:
            now = time.time()
            self.revoked = {u: t for u, t in self.revoked.items() if t > now}
            self.revoked[uid] = now + TTL


@dataclass
class Lease:
    holder: tuple[str, str] | None = None
    deadline: float = 0.0
    needs_hold: bool = False

    def owned(self, identity: tuple[str, str]):
        return self.holder == identity and self.deadline > time.monotonic()

    def claim(self, identity: tuple[str, str], *, takeover=False):
        now = time.monotonic()
        if self.holder and self.holder != identity and self.deadline > now:
            return False
        if not self.owned(identity) and not takeover:
            return False
        self.holder = identity
        self.deadline = now + LEASE_SECONDS
        return True

    def expire(self, *, interactive: bool):
        if self.holder and time.monotonic() >= self.deadline:
            self.holder = None
            self.needs_hold = interactive


def controller(user: str, tab: str):
    if not TAB.fullmatch(tab):
        raise HTTPException(400, "缺少浏览器控制标识")
    return user, tab
