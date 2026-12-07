"""`vipr pilot commit-own <id> -m MSG`: commit only the claimed step's Files: (plus todo.md)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import claims, todo


class CommitError(Exception):
    pass


def _git(root: Path, *a: str) -> str:
    r = subprocess.run(["git", *a], cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise CommitError((r.stderr or r.stdout).strip() or f"git {a[0]} failed")
    return r.stdout


def _owns(path: str, files: list[str]) -> bool:
    return any(path == f or path.startswith(f + "/") for f in files)


def commit_own(root: Path, id: str, msg: str) -> None:
    active = claims.active(root)
    if id not in active:
        raise CommitError(f"{id} is not claimed")
    tl = root / "todo.md"
    items = todo.parse(tl.read_text() if tl.is_file() else "", "", root=root)
    steps = {s.id: s for it in items for s in it.steps}
    if id not in steps:
        raise CommitError(f"{id} not in todo.md")
    mine = steps[id].files
    others = [f for k in active if k != id and k in steps for f in steps[k].files]
    staged = _git(root, "diff", "--cached", "--name-only").splitlines()
    clash = [p for p in staged if _owns(p, others) and not _owns(p, mine)]
    if clash:
        raise CommitError(f"staged paths owned by other claims: {', '.join(clash)}")
    _git(root, "add", "--", *mine, "todo.md")
    _git(root, "commit", "-m", msg)
