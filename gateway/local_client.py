"""Local operator entry points. Never send a project key to an unverified port."""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
from pathlib import Path

import httpx

from gateway.access import instance_proof


async def verify_instance(client: httpx.AsyncClient, directory: Path) -> str:
    key = (directory / "console.key").read_text().strip()
    nonce = secrets.token_hex(24)
    if client.base_url.host != "127.0.0.1" or not client.base_url.path.endswith("/v1/"):
        raise ValueError("expected a local console URL")
    response = await client.get("health", headers={"X-Duplex-Challenge": nonce}, follow_redirects=False)
    proof = response.headers.get("x-duplex-proof", "")
    if response.status_code != 401 or not secrets.compare_digest(
        proof.encode(), instance_proof(key.encode(), nonce).encode()
    ):
        raise RuntimeError("no matching private DuplexNav gateway on this port")
    return key


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("url", "status"))
    args = parser.parse_args()
    port = int(os.environ.get("DUPLEX_PORT", 7861))
    origin = f"http://127.0.0.1:{port}"
    folder = Path(os.environ.get("DUPLEX_LOCAL", ".local"))
    async with httpx.AsyncClient(base_url=origin + "/v1/", trust_env=False, timeout=10) as api:
        try:
            key = await verify_instance(api, folder)
        except httpx.ConnectError:
            raise SystemExit(
                f"Cannot connect to DuplexNav at {origin}. "
                "Run 'bash scripts/stack.sh up console' and retry."
            ) from None
        except (httpx.HTTPError, OSError, RuntimeError) as exc:
            raise SystemExit(
                f"DuplexNav at {origin} is not ready or has a different key ({type(exc).__name__})."
            ) from None
        if args.action == "url":
            public = os.environ.get("DUPLEX_PUBLIC_ORIGIN", origin).rstrip("/")
            print(public + "/#key=" + key)
            return
        (await api.post("login", headers={"X-Duplex-Client": "cli"}, json={"key": key})).raise_for_status()
        info = (await api.get("health")).raise_for_status().json()
        print(info["protocol"], info["release"])
        for name, ok in info["services"].items():
            print(f"{name:<12}", info["details"].get(name, "ready" if ok else "offline"))
        await api.post("logout", headers={"X-Duplex-Client": "cli"})


if __name__ == "__main__":
    asyncio.run(main())
