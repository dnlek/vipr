"""Route each picked step to an executor ladder, ordered by the harness router."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from orchestrator.harness import router, stats
from orchestrator.harness.store import resolve_path

LADDER = ["haiku", "sonnet", "opus"]
_PAREN = re.compile(r"\(([^)]*)\)")


def _cfg(root: Path) -> dict[str, Any]:
    try:
        c = json.loads((Path(root) / ".autopilot" / "config.json").read_text())
    except (OSError, ValueError):
        return {}
    return c if isinstance(c, dict) else {}


def _tag(entry: dict[str, Any], step: Any, ladder: list[str]) -> str | None:
    """entry["tag"], else the first `;` part of a step parenthetical that is in the ladder."""
    if entry.get("tag"):
        return entry["tag"]
    for m in _PAREN.finditer(getattr(step, "text", "") or ""):
        for part in m.group(1).split(";"):
            if part.strip() in ladder:
                return part.strip()
    return None


def _stats(db: str | None) -> list[dict[str, Any]]:
    if not resolve_path(db).is_file():  # stats() would create an empty db
        return []
    try:
        return stats.stats(db)
    except sqlite3.Error:
        return []


def route(
    root: Path, picked: list[dict[str, Any]], steps: dict[str, Any], db: str | None = None
) -> list[dict[str, Any]]:
    """Add "model" (first choice) and "ladder" (the rest) to each picked entry."""
    cfg = _cfg(root)
    ladder = [m for m in cfg.get("ladder") or LADDER if isinstance(m, str)] or LADDER
    rows = _stats(db)
    costs = {
        r["model"]: r.get("cost_per_accepted") or r.get("cost_p50") for r in rows if r.get("model")
    }
    out = []
    for e in picked:
        tag = _tag(e, steps.get(e.get("id")), ladder)
        mine = ladder
        if tag in ladder and cfg.get("ladder_floor") != "any":
            mine = ladder[ladder.index(tag) :]
        job = SimpleNamespace(
            choices=[{"model": m} for m in mine],
            kind=e.get("kind") or "unknown",
            task_id=str(e.get("id")),
        )
        choices = router.order(job, rows, costs)[0] if tag in ladder else job.choices
        ms = [c["model"] for c in choices]
        out.append({**e, "model": ms[0], "ladder": ms[1:]})
    return out
