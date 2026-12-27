"""Single-writer per-attempt journal and rebuildable SQLite projections."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from contracts.messages import Event


def atomic(path: Path, content: str | bytes):
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex[:6]}")
    try:
        if isinstance(content, bytes):
            tmp.write_bytes(content)
        else:
            tmp.write_text(content, encoding="utf8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def save(path: Path, data: Any):
    atomic(path, json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2))


def load(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        return default


SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (run_id TEXT, epoch INTEGER, start_ms INTEGER, PRIMARY KEY(run_id,epoch));
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, event_id TEXT UNIQUE, kind TEXT, wall_ns INTEGER, sim_s REAL, wire TEXT);
CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY, step INTEGER, sim_s REAL, frame TEXT, keyframe INTEGER, pitch REAL);
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, parent TEXT, instruction TEXT, state TEXT, stage INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS entities (id TEXT PRIMARY KEY, first_seen TEXT, last_seen TEXT, confidence REAL, evidence_ids TEXT, pose_source TEXT);
CREATE TABLE IF NOT EXISTS actions (seq INTEGER PRIMARY KEY, source TEXT, version INTEGER, session TEXT, status TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS route_edges (src TEXT, dst TEXT, action_seq INTEGER, feedback TEXT, PRIMARY KEY(src,dst));
"""


class Journal:
    def __init__(self, run_id: str, epoch: int, path: Path | None = None):
        self.path = path
        self.run_id = run_id
        self.epoch = epoch
        self.seq = 0
        self.events: list[Event] = []
        self._file = self._db = None
        self._last_flush = 0.0
        if path:
            path.mkdir(parents=True, exist_ok=True)
            (path / "frames").mkdir(exist_ok=True)
            # A resumed benchmark creates a fresh attempt. Never mix its event IDs
            # and frame clock with a partial recording from another process.
            self._file = (path / "events.jsonl").open("x", encoding="utf8", buffering=1)
            self._db = sqlite3.connect(path / "episode.sqlite", check_same_thread=False)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(SCHEMA)
            self.sql("INSERT INTO attempts VALUES(?,?,?)", run_id, epoch, time.time_ns() // 1_000_000)

    def sql(self, statement: str, *args):
        if self._db:
            self._db.execute(statement, args)

    def emit(self, kind: str, payload: dict, *, version: int, session: str, frame=None) -> Event:
        self.seq += 1
        event = Event(
            seq=self.seq,
            event_id=uuid4().hex,
            run_id=self.run_id,
            episode_epoch=self.epoch,
            goal_version=version,
            session_id=session,
            source_observation_id=frame.observation_id if frame else None,
            sim_time_s=frame.sim_time_s if frame else None,
            step_id=frame.step_id if frame else None,
            wall_time_ms=time.time_ns() // 1_000_000,
            wall_monotonic_ns=time.monotonic_ns(),
            kind=kind,
            payload=payload,
        )
        self.events.append(event)
        if self._file:
            wire = event.model_dump_json()
            self._file.write(wire + "\n")
            self.sql(
                "INSERT INTO events VALUES(?,?,?,?,?,?)",
                event.seq,
                event.event_id,
                kind,
                event.wall_monotonic_ns,
                event.sim_time_s,
                wire,
            )
            if kind.startswith("action."):
                self.sql(
                    "INSERT INTO actions VALUES(?,?,?,?,?,?)",
                    event.seq,
                    event.source_observation_id,
                    version,
                    session,
                    kind.split(".")[-1],
                    json.dumps(payload),
                )
            if time.monotonic() - self._last_flush > 0.8:
                self._db.commit()
                self._last_flush = time.monotonic()
        return event

    def snapshot(self, value: dict):
        if self.path:
            save(self.path / "state.json", value)
        for task in value.get("tasks", []):
            self.sql(
                "INSERT OR REPLACE INTO tasks VALUES(?,?,?,?,?,?)",
                task["id"],
                task["parent"],
                task["instruction"],
                task["state"],
                task["stage"],
                json.dumps(task, ensure_ascii=False),
            )

    def close(self):
        if self._db:
            self._db.commit()
            self._db.close()
            self._db = None
        if self._file:
            self._file.close()
            self._file = None
