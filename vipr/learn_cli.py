"""`vipr learn`: review queue for learned knowledge (candidate and trial items)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from orchestrator.harness import knowledge

BY = "cli"
PENDING = ("candidate", "trial")


def _isatty() -> bool:  # patched in tests
    return sys.stdin.isatty() and sys.stdout.isatty()


def _embedder():
    try:
        from orchestrator.index import default_embedder

        return default_embedder()
    except Exception:
        return None  # edit() drops the stale vector; retrieval falls back to BM25


def pending(kind: str | None = None, db: str | None = None) -> list[dict[str, Any]]:
    sql = (
        "SELECT id, kind, type, scope, status, text, source, in_n, in_wins, out_n, out_wins,"
        " reviewed FROM knowledge WHERE status IN (?,?)"
    )
    args: list[str] = list(PENDING)
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    cur = knowledge._conn(db).execute(sql + " ORDER BY created, rowid", args)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _print(rows: list[dict[str, Any]]) -> None:
    for r in rows:
        print(
            f"{r['id']}  {r['kind']}  {r['type']}  scope={r['scope'] or '-'}  {r['status']}"
            f"  src={r['source'] or '-'}  trial in={r['in_wins']}/{r['in_n']}"
            f" out={r['out_wins']}/{r['out_n']}"
        )
        print("    " + r["text"].replace("\n", "\n    "))


def _edit_in_editor(text: str) -> str | None:
    editor = os.environ.get("EDITOR", "vi")
    with tempfile.NamedTemporaryFile("w+", suffix=".md", delete=False) as f:
        f.write(text)
        path = f.name
    try:
        subprocess.run([*editor.split(), path], check=True)
        with Path(path).open() as f:
            new = f.read().strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    finally:
        Path(path).unlink()
    return new or None


def _review(db: str | None, kind: str | None) -> int:
    rows = pending(kind, db)
    if not _isatty():
        _print(rows)
        return 2
    for r in rows:
        _print([r])
        while True:
            c = input("[a]pprove [r]eject [e]dit [s]kip [q]uit> ").strip().lower()[:1]
            if c == "a":
                knowledge.set_status(r["id"], "trial", BY, db)
            elif c == "r":
                knowledge.set_status(r["id"], "retired", BY, db)
            elif c == "e":
                new = _edit_in_editor(r["text"])
                if new is None:
                    print("edit cancelled")
                    continue
                knowledge.edit(r["id"], new, _embedder(), BY, db)
                knowledge.set_status(r["id"], "trial", BY, db)
            elif c == "q":
                return 0
            elif c != "s":
                continue
            break
    return 0


def main_learn(args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="vipr learn")
    sub = p.add_subparsers(dest="cmd", required=True)
    pe = sub.add_parser("pending")
    pe.add_argument("--kind")
    pe.add_argument("--json", action="store_true")
    for name in ("approve", "reject", "edit"):
        s = sub.add_parser(name)
        s.add_argument("id")
        if name == "edit":
            g = s.add_mutually_exclusive_group(required=True)
            g.add_argument("--text")
            g.add_argument("--file")
    rv = sub.add_parser("review")
    rv.add_argument("--kind")
    for s in sub.choices.values():
        s.add_argument("--db")
    ns = p.parse_args(args)

    if ns.cmd == "pending":
        rows = pending(ns.kind, ns.db)
        if ns.json:
            print(json.dumps(rows))
        else:
            _print(rows)
        return 0
    if ns.cmd == "review":
        return _review(ns.db, ns.kind)
    if knowledge.get(ns.id, ns.db) is None:
        print(f"no such item: {ns.id}", file=sys.stderr)
        return 1
    if ns.cmd == "approve":
        knowledge.set_status(ns.id, "trial", BY, ns.db)
    elif ns.cmd == "reject":
        knowledge.set_status(ns.id, "retired", BY, ns.db)
    else:
        text = ns.text if ns.text is not None else Path(ns.file).read_text().strip()
        knowledge.edit(ns.id, text, _embedder(), BY, ns.db)
        knowledge.set_status(ns.id, "trial", BY, ns.db)
    print(f"{ns.cmd} {ns.id}")
    return 0
