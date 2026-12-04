"""Learn from outcomes: passing attempts become exemplars, earlier failures become lessons."""

from __future__ import annotations

import json
import math
import re
import time

from orchestrator import config
from orchestrator.harness import knowledge, notify
from orchestrator.index import _encoding

CAP = 200  # active exemplars per kind
DUP = 0.95  # cosine at or above which a pass is a duplicate
PROMPT_TOKENS = 80  # prompt tokens kept in an exemplar


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.hypot(*a), math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


def _notify_pending(conn, db: str | None) -> None:
    try:
        by = dict(
            conn.execute(
                "SELECT type, COUNT(*) FROM knowledge WHERE status='candidate' GROUP BY type"
            )
        )
        review = "vipr learn review"
        ev = {"event": "pending", "n": sum(by.values()), "by_type": by, "review": review}
        notify.send(ev, db)
    except Exception:  # notifying must never fail learning
        pass


def _lift(conn, id_: str, kind: str, type_: str, in_n, in_wins, out_n, out_wins, db) -> None:
    trial_min = config.harness_learn()["trial_min"]
    if in_n < trial_min or out_n < trial_min:
        return
    lift = (in_wins + 1) / (in_n + 2) - (out_wins + 1) / (out_n + 2)
    ev = {"id": id_, "kind": kind, "type": type_, "lift": lift}
    if lift >= 0:
        knowledge.set_status(id_, "active", "trial", db)
        notify.send({"event": "promoted", **ev}, db)
    else:
        knowledge.set_status(id_, "retired", "trial", db)
        notify.send({"event": "retired", "reason": "trial", **ev}, db)


def on_outcome(db: str | None, task_id: str, attempt: int, ok: bool) -> None:
    """Count an outcome for trial items shown (in) or held out (out); decide at trial_min."""
    conn = knowledge._conn(db)
    row = conn.execute(
        "SELECT knowledge_ids, held_out FROM calls"
        " WHERE task_id=? AND attempt=? AND knowledge_ids IS NOT NULL ORDER BY id DESC LIMIT 1",
        (task_id, attempt),
    ).fetchone()
    if row is None:
        return
    for ids, side in ((json.loads(row[0] or "[]"), "in"), (json.loads(row[1] or "[]"), "out")):
        for id_ in ids:
            with conn:
                conn.execute(
                    f"UPDATE knowledge SET {side}_n={side}_n+1, {side}_wins={side}_wins+?"
                    " WHERE id=? AND status='trial'",
                    (int(ok), id_),
                )
    for id_ in {*json.loads(row[0] or "[]"), *json.loads(row[1] or "[]")}:
        r = conn.execute(
            "SELECT kind, type, in_n, in_wins, out_n, out_wins FROM knowledge"
            " WHERE id=? AND status='trial'",
            (id_,),
        ).fetchone()
        if r:
            _lift(conn, id_, r[0], r[1], *r[2:], db)


def expire(db: str | None = None, days: int | None = None) -> int:
    """Retire unused active/trial exemplars and rules (docs are user-added). Returns the count."""
    days = config.harness_learn()["expire_days"] if days is None else days
    cutoff = time.time() - days * 86400
    conn = knowledge._conn(db)
    rows = conn.execute(
        "SELECT id, kind, type FROM knowledge WHERE status IN ('active','trial')"
        " AND type IN ('exemplar','rule') AND COALESCE(last_used, created) < ?",
        (cutoff,),
    ).fetchall()
    for id_, kind, type_ in rows:
        knowledge.set_status(id_, "retired", "expire", db)
        ev = {"event": "retired", "id": id_, "kind": kind, "type": type_}
        notify.send({**ev, "lift": None, "reason": "unused"}, db)
    return len(rows)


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
    # shortcut: truncated prompt, summarise with a cheap model when exemplars retrieve poorly
    enc = _encoding()
    task = enc.decode(enc.encode(prompt)[:PROMPT_TOKENS])
    text = f"Task: {task}\nAnswer:\n{output or ''}"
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
    else:
        _notify_pending(conn, db)
    if len(items) + 1 > CAP:
        with conn:
            conn.execute(
                "UPDATE knowledge SET status='retired' WHERE id IN (SELECT id FROM knowledge"
                " WHERE kind=? AND type='exemplar' AND status IN ('candidate','trial','active')"
                " ORDER BY uses, wins, created, rowid LIMIT ?)",
                (kind, len(items) + 1 - CAP),
            )


CLUSTER = 0.85  # cosine at or above which lessons (or a lesson cluster and a rule) are alike
MIN_LESSONS = 3

NEW_PROMPT = (
    "These problems recur in outputs of kind {kind!r}:\n{problems}\n\n"
    "Write ONE imperative rule, at most 40 words, that prevents them. Reply with the rule only."
)
MERGE_PROMPT = (
    "Existing rule: {rule}\n\nNew recurring problems for kind {kind!r}:\n{problems}\n\n"
    "Rewrite the rule so it also prevents these problems. Imperative, at most 40 words. "
    "Reply with the rule only."
)


def approve(id_: str, by: str, db: str | None = None) -> None:
    """Move an item to `trial`; a merge candidate (`replaces:<id>` source) retires the old rule."""
    knowledge.set_status(id_, "trial", by, db)
    row = knowledge.get(id_, db)
    m = re.search(r"replaces:(\w+)", (row or {}).get("source") or "")
    if m:
        knowledge.set_status(m.group(1), "retired", by, db)


def _clusters(items: list[tuple], embed: knowledge.Embedder) -> list[list[tuple]]:
    """Greedy: join the first cluster whose first member is within CLUSTER, else start one."""
    vecs = embed([it[1] for it in items])
    out: list[tuple[list[float], list[tuple]]] = []
    for it, v in zip(items, vecs, strict=True):
        for head, members in out:
            if _cos(head, v) >= CLUSTER:
                members.append(it)
                break
        else:
            out.append((v, [it]))
    return [m for _, m in out]


def distill(db: str | None, model, embed: knowledge.Embedder) -> list[str]:
    """Turn clusters of >= 3 similar lessons into candidate rules. `model(prompt) -> str` is
    injected (this module does no I/O of its own). Consumed lessons are deleted so a rerun
    does not duplicate the rule. Returns the new rule ids."""
    conn = knowledge._conn(db)
    by_kind: dict[str, list[tuple]] = {}
    for rid, kind, problems, scope in conn.execute(
        "SELECT rowid, kind, problems, scope FROM lessons ORDER BY rowid"
    ).fetchall():
        text = "; ".join(json.loads(problems or "[]"))
        if text.strip():
            by_kind.setdefault(kind, []).append((rid, text, scope))
    new_ids: list[str] = []
    for kind, items in by_kind.items():
        for cl in _clusters(items, embed):
            if len(cl) < MIN_LESSONS:
                continue
            problems = "\n".join(f"- {t}" for _, t, _ in cl)
            scopes = {s for _, _, s in cl}
            scope = scopes.pop() if len(scopes) == 1 else None
            cvec = [sum(c) / len(cl) for c in zip(*embed([t for _, t, _ in cl]), strict=True)]
            old = None
            for id_, text, dim, blob in conn.execute(
                "SELECT id, text, dim, vector FROM knowledge WHERE kind=? AND type='rule'"
                " AND status IN ('candidate','trial','active')",
                (kind,),
            ).fetchall():
                if blob and dim == len(cvec) and _cos(cvec, knowledge._unpack(blob)) >= CLUSTER:
                    old = (id_, text)
                    break
            lessons = "lessons:" + ",".join(str(r) for r, _, _ in cl)
            if old:
                prompt = MERGE_PROMPT.format(rule=old[1], kind=kind, problems=problems)
                source = f"replaces:{old[0]};{lessons}"
            else:
                prompt = NEW_PROMPT.format(kind=kind, problems=problems)
                source = lessons
            rule = (model(prompt) or "").strip()
            if not rule:
                continue
            new_ids += knowledge.add(kind, "rule", [rule], source, embed, db, scope=scope)
            with conn:
                conn.execute(
                    f"DELETE FROM lessons WHERE rowid IN ({','.join('?' * len(cl))})",
                    [r for r, _, _ in cl],
                )
    if new_ids:
        if config.harness_learn()["approve"].get("rule") == "auto":
            for i in new_ids:
                approve(i, "auto", db)
        else:
            _notify_pending(conn, db)
    return new_ids
