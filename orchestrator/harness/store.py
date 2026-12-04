"""SQLite call log and outcomes. A broken DB never fails a job: errors go to stderr via logging."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

SCHEMA_VERSION = 4
DEFAULT_DB = "~/.local/share/vipr/harness.db"
ENV_DB = "VIPR_HARNESS_DB"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY, ts REAL, job_id TEXT, task_id TEXT, kind TEXT, attempt INTEGER,
  arm TEXT, model TEXT, provider TEXT, tokens_in INTEGER, tokens_out INTEGER, cached INTEGER,
  reasoning INTEGER, cost_usd REAL, estimate_usd REAL, ms INTEGER, outcome TEXT,
  prompt TEXT, output TEXT, knowledge_ids TEXT, scope TEXT, held_out TEXT);
CREATE TABLE IF NOT EXISTS outcomes(
  task_id TEXT, attempt INTEGER, ts REAL, ok INTEGER, problems_json TEXT);
CREATE TABLE IF NOT EXISTS prices(
  model TEXT PRIMARY KEY, prompt REAL, completion REAL, fetched_at REAL);
CREATE TABLE IF NOT EXISTS lessons(kind TEXT, problems TEXT, ts REAL, scope TEXT, task_id TEXT);
CREATE TABLE IF NOT EXISTS knowledge (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    text TEXT NOT NULL,
    source TEXT,
    dim INTEGER,
    vector BLOB,
    uses INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    scope TEXT,
    in_n INTEGER DEFAULT 0,
    in_wins INTEGER DEFAULT 0,
    out_n INTEGER DEFAULT 0,
    out_wins INTEGER DEFAULT 0,
    last_used REAL,
    reviewed TEXT
);
CREATE INDEX IF NOT EXISTS knowledge_kind ON knowledge(kind, status);
CREATE TABLE IF NOT EXISTS notices(event TEXT PRIMARY KEY, ts REAL);
"""
# columns added after the first release of each table: (table, column, type)
_ADDED = (
    ("calls", "prompt", "TEXT"), ("calls", "output", "TEXT"), ("calls", "knowledge_ids", "TEXT"),
    ("calls", "scope", "TEXT"), ("calls", "held_out", "TEXT"),
    ("lessons", "scope", "TEXT"), ("lessons", "task_id", "TEXT"),
    ("knowledge", "scope", "TEXT"),
    ("knowledge", "in_n", "INTEGER DEFAULT 0"), ("knowledge", "in_wins", "INTEGER DEFAULT 0"),
    ("knowledge", "out_n", "INTEGER DEFAULT 0"), ("knowledge", "out_wins", "INTEGER DEFAULT 0"),
    ("knowledge", "last_used", "REAL"), ("knowledge", "reviewed", "TEXT"),
)  # fmt: skip

# shortcut: one cached connection per (process, path), never closed; upgrade if threads appear
_conns: dict[str, sqlite3.Connection] = {}


def resolve_path(db: str | None = None) -> Path:
    """`--db` wins, then env VIPR_HARNESS_DB, then the default."""
    return Path(db or os.environ.get(ENV_DB) or DEFAULT_DB).expanduser()


def _connect(path: Path) -> sqlite3.Connection:
    key = str(path)
    conn = _conns.get(key)
    if conn is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(key, timeout=5)
        conn.execute("PRAGMA journal_mode=WAL")
        if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            conn.executescript(_SCHEMA)
            for table, col, typ in _ADDED:
                have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
                if col not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            conn.execute("UPDATE knowledge SET status='candidate' WHERE status='proposed'")
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        _conns[key] = conn
    return conn


def _write(db: str | None, sql: str, rows: list[tuple[Any, ...]]) -> bool:
    try:
        conn = _connect(resolve_path(db))
        with conn:
            conn.executemany(sql, rows)
    except (sqlite3.Error, OSError) as e:
        log.warning("harness store write failed: %s", e)
        return False
    return True


def record_calls(
    db: str | None,
    job: Any,
    job_id: str,
    calls: list[dict[str, Any]],
    output: str | None = None,
    knowledge_ids: list[str] | None = None,
    held_out: list[str] | None = None,
) -> bool:
    """`output`, `knowledge_ids` and `held_out` are kept (with the prompt) only when
    `job.learn` is true, on the last non-embed call row."""
    ts = time.time()
    learn_on = bool(getattr(job, "learn", True))
    scope = getattr(job, "scope", None)
    last = max((i for i, c in enumerate(calls) if not c.get("embed")), default=-1)
    rows = [
        (
            ts, job_id, job.task_id, job.kind, job.attempt, job.arm, c.get("model"),
            c.get("provider"), c.get("tokens_in"), c.get("tokens_out"), c.get("cached"),
            c.get("reasoning"), c.get("cost_usd"), c.get("estimate_usd"), c.get("ms"),
            c.get("outcome"),
            job.prompt if learn_on and i == last else None,
            output if learn_on and i == last else None,
            json.dumps(knowledge_ids or []) if learn_on and i == last else None,
            scope,
            json.dumps(held_out or []) if learn_on and i == last else None,
        )
        for i, c in enumerate(calls)
    ]  # fmt: skip
    sql = (
        "INSERT INTO calls(ts, job_id, task_id, kind, attempt, arm, model, provider, tokens_in,"
        " tokens_out, cached, reasoning, cost_usd, estimate_usd, ms, outcome,"
        " prompt, output, knowledge_ids, scope, held_out)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    return _write(db, sql, rows)


def record_outcome(
    db: str | None,
    task_id: str,
    attempt: int,
    ok: bool,
    problems: list,
    embed: Any = None,
) -> bool:
    row = (task_id, attempt, time.time(), int(ok), json.dumps(problems))
    sql = "INSERT INTO outcomes(task_id, attempt, ts, ok, problems_json) VALUES(?,?,?,?,?)"
    if not _write(db, sql, [row]):
        return False
    from orchestrator.harness import learn  # lazy: learn imports knowledge, which imports us

    try:
        learn.on_outcome(db, task_id, attempt, ok)
    except Exception as e:  # a learning failure never fails the outcome
        log.warning("harness learn failed: %s", e)
    if ok:
        try:
            learn.on_pass(db, task_id, attempt, embed)
        except Exception as e:  # a learning failure never fails the outcome
            log.warning("harness learn failed: %s", e)
    return True
