"""Learn from outcomes: passing attempts become exemplars, earlier failures become lessons."""

from __future__ import annotations

import json
import math
import time

from orchestrator import config
from orchestrator.harness import knowledge

CAP = 200  # active exemplars per kind
DUP = 0.95  # cosine at or above which a pass is a duplicate


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.hypot(*a), math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


def on_pass(db: str | None, task_id: str, attempt: int, embed: knowledge.Embedder | None) -> None:
    """Call after an ok outcome is recorded. No-op when the call row holds no prompt (learn off)."""
    conn = knowledge._conn(db)
    row = conn.execute(
        "SELECT kind, prompt, output, knowledge_ids, scope FROM calls"
        " WHERE task_id=? AND attempt=? AND prompt IS NOT NULL ORDER BY id DESC LIMIT 1",
        (task_id, attempt),
    ).fetchone()
    if row is None:
        return
    kind, prompt, output, kids, scope = row
    knowledge.bump_wins(json.loads(kids or "[]"), db)
    failed = [
        json.loads(r[0])
        for r in conn.execute(
            "SELECT problems_json FROM outcomes WHERE task_id=? AND ok=0 AND attempt<? ORDER BY ts",
            (task_id, attempt),
        )
    ]
    if failed:
        with conn:
            conn.execute(
                "INSERT INTO lessons(kind, problems, ts, scope, task_id) VALUES(?,?,?,?,?)",
                (kind, json.dumps([p for ps in failed for p in ps]), time.time(), scope, task_id),
            )
    text = f"{prompt}\n\n{output or ''}"
    vec = embed([text])[0] if embed else None
    items = conn.execute(
        "SELECT id, text, dim, vector FROM knowledge"
        " WHERE kind=? AND type='exemplar' AND status IN ('candidate','trial','active')",
        (kind,),
    ).fetchall()
    for id_, t, dim, blob in items:
        same = (
            vec is not None and blob and dim == len(vec)
            and _cos(vec, knowledge._unpack(blob)) >= DUP
        ) or (vec is None and t == text)  # fmt: skip
        if same:
            knowledge.bump_wins([id_], db)
            return
    emb = (lambda _: [vec]) if vec else None
    ids = knowledge.add(
        kind, "exemplar", [text], f"outcome:{task_id}:{attempt}", emb, db, scope=scope
    )
    if config.harness_learn()["approve"].get("exemplar") == "auto":
        knowledge.set_status(ids[0], "trial", "auto", db)
    if len(items) + 1 > CAP:
        with conn:
            conn.execute(
                "UPDATE knowledge SET status='retired' WHERE id IN (SELECT id FROM knowledge"
                " WHERE kind=? AND type='exemplar' AND status IN ('candidate','trial','active')"
                " ORDER BY uses, wins, created, rowid LIMIT ?)",
                (kind, len(items) + 1 - CAP),
            )
