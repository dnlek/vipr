"""Knowledge store: per-kind docs, exemplars, rules; BM25 + cosine fused with RRF."""

from __future__ import annotations

import array
import hashlib
import json
import sqlite3
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orchestrator.harness import store
from orchestrator.retrieve import bm25_rank, cosine_rank, rrf_fuse

TYPES = ("doc", "exemplar", "rule")
STATUSES = ("candidate", "trial", "active", "retired")
HEADER = "Known for this task:"

Embedder = Callable[[list[str]], list[list[float]]]


def _conn(db: str | None) -> sqlite3.Connection:
    return store._connect(store.resolve_path(db))


def _pack(vec: list[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _unpack(blob: bytes) -> list[float]:
    a = array.array("f")
    a.frombytes(blob)
    return a.tolist()


def add(
    kind: str,
    type: str,
    texts: list[str],
    source: str | None = None,
    embed: Embedder | None = None,
    db: str | None = None,
    status: str | None = None,
    scope: str | None = None,
) -> list[str]:
    """Store one item per text; returns the new ids. Vectors only when `embed` is given."""
    if type not in TYPES:
        raise ValueError(f"unknown type: {type!r}")
    status = status or ("active" if type == "doc" else "candidate")
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status!r}")
    texts = [t for t in texts if t.strip()]
    if not texts:
        return []
    vecs: list[list[float] | None] = list(embed(texts)) if embed else [None] * len(texts)
    now = time.time()
    ids = [uuid.uuid4().hex[:12] for _ in texts]
    rows = [
        (
            i,
            kind,
            type,
            status,
            t,
            source,
            len(v) if v else None,
            _pack(v) if v else None,
            now,
            scope,
        )
        for i, t, v in zip(ids, texts, vecs, strict=True)
    ]
    conn = _conn(db)
    with conn:
        conn.executemany(
            "INSERT INTO knowledge (id, kind, type, status, text, source, dim, vector, created,"
            " scope) VALUES (?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
    return ids


def search(
    kind: str,
    query: str,
    k: int = 5,
    max_tokens: int = 500,
    embed: Embedder | list[float] | None = None,
    db: str | None = None,
    task_id: str = "",
    trial_share: float | None = None,
    scope: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """(items, held_out_ids): top `k` active/trial items of `kind` ({id, type, text}), cut to
    `max_tokens`. A trial item is served when sha256(task_id:id)[0]/256 < trial_share (stable per
    task, so every attempt agrees), else held out and its slot goes to the next item.

    `embed` is an embedder, or an already-computed query vector (None: BM25 only).
    """
    rows = _conn(db).execute(
        "SELECT id, type, text, dim, vector, status FROM knowledge"
        " WHERE kind=? AND status IN ('active','trial')"
        " AND (scope IS NULL OR scope = ?) ORDER BY created, rowid",
        (kind, scope),
    ).fetchall()  # fmt: skip
    if not rows:
        return [], []
    rankings = [bm25_rank(query, [r[2] for r in rows])]
    qvec = embed if isinstance(embed, list) else (embed([query])[0] if embed else None)
    if qvec:
        idx = [i for i, r in enumerate(rows) if r[4] and r[3] == len(qvec)]
        order = cosine_rank(qvec, [_unpack(rows[i][4]) for i in idx])
        rankings.append([idx[j] for j in order])
    from orchestrator.index import _encoding

    enc = _encoding()
    if trial_share is None:
        from orchestrator import config

        trial_share = config.harness_learn()["trial_share"]
    out: list[dict[str, Any]] = []
    held: list[str] = []
    used = 0
    for i in rrf_fuse(rankings):
        if len(out) >= k:
            break
        id_, type_, text = rows[i][:3]
        if rows[i][5] == "trial":
            h = hashlib.sha256(f"{task_id}:{id_}".encode()).digest()[0] / 256
            if h >= trial_share:
                held.append(id_)
                continue
        n = len(enc.encode(text, disallowed_special=()))
        if used + n > max_tokens:
            break
        used += n
        out.append({"id": id_, "type": type_, "text": text})
    return out, held


def format_block(items: list[dict[str, Any]]) -> str:
    """The system-prompt block for retrieved items; "" when there are none."""
    if not items:
        return ""
    return HEADER + "\n" + "\n".join(f"- {it['text']}" for it in items)


def bump_uses(ids: list[str], db: str | None = None) -> None:
    if not ids:
        return
    conn = _conn(db)
    now = time.time()
    with conn:
        conn.executemany(
            "UPDATE knowledge SET uses = uses + 1, last_used=? WHERE id=?",
            [(now, i) for i in ids],
        )


def bump_wins(ids: list[str], db: str | None = None) -> None:
    if not ids:
        return
    conn = _conn(db)
    with conn:
        conn.executemany("UPDATE knowledge SET wins = wins + 1 WHERE id=?", [(i,) for i in ids])


def get(id: str, db: str | None = None) -> dict[str, Any] | None:
    cur = _conn(db).execute("SELECT * FROM knowledge WHERE id=?", (id,))
    row = cur.fetchone()
    return dict(zip([c[0] for c in cur.description], row, strict=True)) if row else None


def _stamp(by: str) -> str:
    return f"{by} {time.strftime('%Y-%m-%d')}"


def set_status(id: str, status: str, by: str, db: str | None = None) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status!r}")
    conn = _conn(db)
    with conn:
        conn.execute(
            "UPDATE knowledge SET status=?, reviewed=? WHERE id=?", (status, _stamp(by), id)
        )


def edit(id: str, text: str, embed: Embedder | None, by: str, db: str | None = None) -> None:
    """Replace the text, re-embed when `embed` is given (else drop the stale vector)."""
    vec = embed([text])[0] if embed else None
    conn = _conn(db)
    with conn:
        conn.execute(
            "UPDATE knowledge SET text=?, dim=?, vector=?, reviewed=? WHERE id=?",
            (text, len(vec) if vec else None, _pack(vec) if vec else None, _stamp(by), id),
        )


def ls(kind: str | None = None, db: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT id, kind, type, status, uses, wins, source, scope, text FROM knowledge"
    args: tuple[str, ...] = ()
    if kind:
        sql += " WHERE kind=?"
        args = (kind,)
    cur = _conn(db).execute(sql + " ORDER BY created, rowid", args)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def split_file(path: str | Path) -> list[str]:
    """One text per markdown `##` section, or per JSONL line (its `text` field, else the line)."""
    p = Path(path)
    body = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".jsonl":
        out = []
        for line in body.splitlines():
            if not line.strip():
                continue
            v = json.loads(line)
            ok = isinstance(v, dict) and isinstance(v.get("text"), str)
            out.append(v["text"] if ok else line.strip())
        return out
    parts: list[str] = []
    cur: list[str] = []
    for line in body.splitlines():
        if line.startswith("## ") and cur:
            parts.append("\n".join(cur))
            cur = []
        cur.append(line)
    parts.append("\n".join(cur))
    return [s.strip() for s in parts if s.strip()]
