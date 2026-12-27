"""Isolated policy process. The unidirectional input schema excludes all goal annotations."""

from __future__ import annotations

import json
import os
import socket
import sys
import traceback
from pathlib import Path

from adapters.xvi.duplex_policy import DuplexPolicy, EndEpisode
from contracts.messages import RunSpec
from memory.journal import Journal


class OwnerFinished(Exception):
    """The executor reached a terminal state while inference was in flight."""


def send(sock, payload):
    sock.sendall((json.dumps(payload, allow_nan=False, separators=(",", ":")) + "\n").encode())


def receive(reader):
    line = reader.readline(4 * 1024**2)
    if not line.endswith(b"\n"):
        raise EOFError("peer disconnected or oversized message")
    return json.loads(line)


def serve(sock):
    stream = sock.makefile("rb")
    config = receive(stream)
    # The trusted driver picks each episode by ID. Only its instruction is
    # disclosed on reset. No scene, target counts, hidden answers or labels.
    run_id = config.pop("run_id")
    spec = RunSpec.model_validate(dict(config, episode_ids=[1]))
    policy = DuplexPolicy(
        mode=spec.mode,
        profile=spec.policy_profile,
        arc_limit_m=spec.arc_limit_m,
        observer=spec.observer,
        interventions=spec.interventions,
        opening=spec.opening,
        stop_rule=spec.stop_rule,
        room_search=spec.room_search,
    )

    def dispatch(action):
        send(sock, dict(kind="action", action=action))
        ack = receive(stream)
        if ack["kind"] == "finish":
            policy.runtime.emit("action.rejected", reason="executor_already_finished", action=action)
            raise OwnerFinished(ack)
        if ack["kind"] != "accepted":
            raise RuntimeError("missing executor receipt")
        return ack

    send(sock, {"kind": "ready"})
    try:
        while True:
            msg = receive(stream)
            op = msg["kind"]
            if op == "reset":
                journal = Journal(run_id, msg["epoch"], Path(msg["attempt"]))
                policy.reset({"instruction": msg["instruction"]}, journal=journal)
                send(sock, {"kind": "ready"})
            elif op == "progress":
                policy.on_progress(msg["obs"])
            elif op == "decision":
                try:
                    policy.decide(msg["obs"], dispatch)
                except OwnerFinished as end:
                    final = end.args[0]
                    policy.close_episode(final["reason"], failed=final.get("failed", False))
                    send(sock, {"kind": "ready"})
                except EndEpisode as end:
                    send(sock, {"kind": "end", "reason": str(end)})
            elif op == "finish":
                policy.close_episode(msg["reason"], failed=msg.get("failed", False))
                send(sock, {"kind": "ready"})
            elif op == "close":
                return
            else:
                raise ValueError("unknown operation")
    except (EOFError, BrokenPipeError, ConnectionResetError):
        pass
    except Exception as exc:
        traceback.print_exc()
        policy.close_episode(type(exc).__name__, failed=True)
        send(sock, {"kind": "error", "error": str(exc)[:600]})
    finally:
        policy.close()
        stream.close()


if __name__ == "__main__":
    with socket.socket(fileno=int(sys.argv[1])) as conn:
        os.set_inheritable(conn.fileno(), False)
        serve(conn)
