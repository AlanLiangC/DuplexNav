"""Run the upstream Flask renderer on a private parent/child pipe, without opening a TCP listener."""

import runpy
import sys
from multiprocessing.connection import Connection


def main():
    from flask import Flask

    _, fd, entry, *args = sys.argv
    pipe = Connection(int(fd))
    sys.argv = [entry, *args]

    def serve(app, **kwargs):
        client = app.test_client()
        pipe.send_bytes(b"ready")
        while True:
            try:
                payload = pipe.recv_bytes(65536)
            except EOFError:
                return
            response = client.post("/render_gs", data=payload, content_type="application/json")
            if response.status_code != 200:
                raise RuntimeError(f"render_gs: HTTP {response.status_code}: {response.data[:400]}")
            pipe.send_bytes(response.data)

    # Keep the original __main__ parser, scene manager, renderer and request handler intact.
    # Only replace the dev server's public 0.0.0.0 transport inside this dedicated process.
    Flask.run = serve
    runpy.run_path(entry, run_name="__main__")


if __name__ == "__main__":
    main()
