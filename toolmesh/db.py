"""Local SQLite storage for server configurations and test runs."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

DATA_DIR = Path(os.environ.get("TOOLMESH_DATA", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = DATA_DIR / "toolmesh.db"
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS servers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    transport TEXT NOT NULL,
    command TEXT, args TEXT, cwd TEXT, url TEXT,
    env TEXT, headers TEXT,
    auth_type TEXT NOT NULL DEFAULT 'none',
    auth_token TEXT,
    auth_header TEXT NOT NULL DEFAULT 'X-API-Key',
    connect_timeout REAL NOT NULL DEFAULT 10,
    call_timeout REAL NOT NULL DEFAULT 15,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    server_id TEXT NOT NULL,
    status TEXT NOT NULL,           -- queued | running | done | error
    started_at TEXT, finished_at TEXT,
    options TEXT, summary TEXT, result TEXT, log TEXT,
    FOREIGN KEY(server_id) REFERENCES servers(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_runs_server ON runs(server_id, started_at);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect() -> Generator[sqlite3.Connection, None, None]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    try:
        with c:
            yield c
    finally:
        c.close()


def init() -> None:
    with _lock, connect() as c:
        c.executescript(SCHEMA)
        columns = {row["name"] for row in c.execute("PRAGMA table_info(servers)")}
        migrations = {
            "auth_type": "TEXT NOT NULL DEFAULT 'none'",
            "auth_token": "TEXT",
            "auth_header": "TEXT NOT NULL DEFAULT 'X-API-Key'",
            "connect_timeout": "REAL NOT NULL DEFAULT 10",
            "call_timeout": "REAL NOT NULL DEFAULT 15",
        }
        for name, declaration in migrations.items():
            if name not in columns:
                c.execute(f"ALTER TABLE servers ADD COLUMN {name} {declaration}")
        # runs interrupted by a previous shutdown can never finish
        c.execute("UPDATE runs SET status='error', log=COALESCE(log,'') || '\nInterrupted: ToolMesh was restarted.' "
                  "WHERE status IN ('queued','running')")


def _server_row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "name": r["name"], "transport": r["transport"], "command": r["command"],
            "args": json.loads(r["args"] or "[]"), "cwd": r["cwd"], "url": r["url"],
            "env": json.loads(r["env"] or "{}"), "headers": json.loads(r["headers"] or "{}"),
            "auth_type": r["auth_type"], "auth_token": r["auth_token"], "auth_header": r["auth_header"],
            "connect_timeout": r["connect_timeout"], "call_timeout": r["call_timeout"],
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def list_servers() -> list[dict]:
    with _lock, connect() as c:
        rows = c.execute("SELECT * FROM servers ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            s = _server_row(r)
            last = c.execute("SELECT id, status, started_at, summary FROM runs WHERE server_id=? ORDER BY rowid DESC LIMIT 1",
                             (s["id"],)).fetchone()
            s["last_run"] = ({"id": last["id"], "status": last["status"], "started_at": last["started_at"],
                              "summary": json.loads(last["summary"] or "null")} if last else None)
            s["run_count"] = c.execute("SELECT COUNT(*) FROM runs WHERE server_id=?", (s["id"],)).fetchone()[0]
            out.append(s)
        return out


def get_server(sid: str) -> dict | None:
    with _lock, connect() as c:
        r = c.execute("SELECT * FROM servers WHERE id=?", (sid,)).fetchone()
        return _server_row(r) if r else None


def save_server(data: dict, sid: str | None = None) -> dict:
    ts = now()
    vals = (data["name"], data["transport"], data.get("command"), json.dumps(data.get("args") or []),
            data.get("cwd"), data.get("url"), json.dumps(data.get("env") or {}), json.dumps(data.get("headers") or {}),
            data.get("auth_type", "none"), data.get("auth_token"), data.get("auth_header", "X-API-Key"),
            data.get("connect_timeout", 10), data.get("call_timeout", 15))
    with _lock, connect() as c:
        if sid:
            c.execute("UPDATE servers SET name=?, transport=?, command=?, args=?, cwd=?, url=?, env=?, headers=?, "
                      "auth_type=?, auth_token=?, auth_header=?, connect_timeout=?, call_timeout=?, updated_at=? WHERE id=?",
                      (*vals, ts, sid))
        else:
            sid = uuid.uuid4().hex[:12]
            c.execute("INSERT INTO servers (name, transport, command, args, cwd, url, env, headers, auth_type, auth_token, "
                      "auth_header, connect_timeout, call_timeout, created_at, updated_at, id) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (*vals, ts, ts, sid))
    return get_server(sid)  # type: ignore[return-value]


def delete_server(sid: str) -> None:
    with _lock, connect() as c:
        c.execute("DELETE FROM runs WHERE server_id=?", (sid,))
        c.execute("DELETE FROM servers WHERE id=?", (sid,))


def create_run(server_id: str, options: dict) -> str:
    rid = uuid.uuid4().hex[:12]
    with _lock, connect() as c:
        c.execute("INSERT INTO runs (id, server_id, status, started_at, options, log) VALUES (?,?,?,?,?,?)",
                  (rid, server_id, "queued", now(), json.dumps(options), ""))
    return rid


def append_log(rid: str, line: str) -> None:
    with _lock, connect() as c:
        c.execute("UPDATE runs SET log = COALESCE(log,'') || ? , status = CASE WHEN status='queued' THEN 'running' ELSE status END WHERE id=?",
                  (line + "\n", rid))


def finish_run(rid: str, result: dict | None, error: str | None = None) -> None:
    with _lock, connect() as c:
        if result is not None:
            c.execute("UPDATE runs SET status='done', finished_at=?, summary=?, result=? WHERE id=?",
                      (now(), json.dumps(result.get("summary")), json.dumps(result), rid))
        else:
            c.execute("UPDATE runs SET status='error', finished_at=?, log=COALESCE(log,'') || ? WHERE id=?",
                      (now(), f"\nInternal error: {error}\n", rid))


def _run_row(r: sqlite3.Row, full: bool) -> dict:
    d = {"id": r["id"], "server_id": r["server_id"], "status": r["status"], "started_at": r["started_at"],
         "finished_at": r["finished_at"], "options": json.loads(r["options"] or "{}"),
         "summary": json.loads(r["summary"] or "null")}
    if full:
        d["result"] = json.loads(r["result"] or "null")
        d["log"] = r["log"] or ""
    return d


def list_runs(server_id: str | None = None, limit: int = 100) -> list[dict]:
    with _lock, connect() as c:
        if server_id:
            rows = c.execute("SELECT * FROM runs WHERE server_id=? ORDER BY rowid DESC LIMIT ?", (server_id, limit)).fetchall()
        else:
            rows = c.execute("SELECT * FROM runs ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
        return [_run_row(r, False) for r in rows]


def latest_completed_run(server_id: str) -> dict | None:
    with _lock, connect() as c:
        row = c.execute(
            "SELECT * FROM runs WHERE server_id=? AND status='done' ORDER BY rowid DESC LIMIT 1",
            (server_id,),
        ).fetchone()
        return _run_row(row, False) if row else None


def get_run(rid: str) -> dict | None:
    with _lock, connect() as c:
        r = c.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
        return _run_row(r, True) if r else None


def previous_completed_run(run: dict) -> dict | None:
    with _lock, connect() as c:
        r = c.execute("SELECT * FROM runs WHERE server_id=? AND status='done' "
                      "AND rowid < (SELECT rowid FROM runs WHERE id=?) ORDER BY rowid DESC LIMIT 1",
                      (run["server_id"], run["id"])).fetchone()
        return _run_row(r, True) if r else None


def delete_run(rid: str) -> None:
    with _lock, connect() as c:
        c.execute("DELETE FROM runs WHERE id=?", (rid,))
