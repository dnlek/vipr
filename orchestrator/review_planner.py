"""Pick which review perspectives matter for a diff (one cheap JSON call)."""

from __future__ import annotations

import json
import logging

from . import config
from .llm import ollama_chat_json

log = logging.getLogger(__name__)

_RULES = """\
Rules:
- auth / crypto / SQL / network paths -> include "security"
- new files or interface changes -> include "architecture"
- test-only diff -> skip "architecture" and "design"; weight "qa"
- frontend / template files -> include "design"
- config / infra files -> include "security" and "architecture"; skip "qa"
"""


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "perspectives": {"type": "array", "items": {"type": "string"}},
        "priority_files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "change_type": {"type": "string"},
                },
                "required": ["path"],
            },
        },
        "focus_notes": {"type": "string"},
    },
    "required": ["perspectives"],
}

CHANGE_TYPE_ADDENDA = {
    "migration": "Migration files: check reversibility (down path), table locks, and indexes.",
    "config": "Config files: check for leaked secrets and unsafe defaults.",
    "test": "Test files: check coverage gaps and assertion quality.",
    "api_endpoint": "API endpoints: check auth, rate limits, and input validation.",
}


def _path(f) -> str:
    return f if isinstance(f, str) else str(f.get("path", ""))


def change_type_addenda(plan: dict | None) -> str:
    """One addendum per known ``change_type`` among priority files (deduped, first-seen order)."""
    seen: list[str] = []
    for f in (plan or {}).get("priority_files") or []:
        t = f.get("change_type") if isinstance(f, dict) else None
        if t in CHANGE_TYPE_ADDENDA and t not in seen:
            seen.append(t)
    return "".join(f"\n\n{CHANGE_TYPE_ADDENDA[t]}" for t in seen)


def _all(reason: str = "") -> dict:
    if reason:
        log.warning("[review-plan] %s — using all perspectives", reason)
    return {
        "perspectives": [p["name"] for p in config.PERSPECTIVES],
        "priority_files": [],
        "focus_notes": "",
    }


def plan_reviews(diff: str, task: dict, repo_map: str, cfg: dict) -> dict:
    """Return ``{perspectives, priority_files, focus_notes}``; all perspectives on any failure."""
    names = [p["name"] for p in config.PERSPECTIVES]
    try:
        system = (
            "You plan a code review. Choose which review perspectives apply to the diff.\n"
            f"Available perspectives: {', '.join(names)}.\n{_RULES}"
            'Reply ONLY with JSON: {"perspectives": [names], "priority_files": '
            '[{"path": str, "change_type": "migration|config|test|api_endpoint|other"}], '
            '"focus_notes": "short string"}'
        )
        user = (
            f"Task: {json.dumps(task, default=str)[:2000]}\n\n"
            f"Repo map:\n{(repo_map or '')[:4000]}\n\nDiff:\n{(diff or '')[:12000]}"
        )
        res = ollama_chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.1,
            max_tokens=1024,
            tag="review-plan",
            role="review_planner",
            schema=PLAN_SCHEMA,
        )
        if not isinstance(res, dict):
            return _all("non-dict response")
        persp = res.get("perspectives")
        if not isinstance(persp, list) or not persp:
            return _all("missing perspectives")
        if any(not isinstance(p, str) or p not in names for p in persp):
            return _all(f"unknown perspective in {persp!r}")
        files = res.get("priority_files")
        notes = res.get("focus_notes")
        files = files if isinstance(files, list) else []
        return {
            "perspectives": [n for n in names if n in persp],
            "priority_files": [
                f for f in files
                if isinstance(f, str) or (isinstance(f, dict) and isinstance(f.get("path"), str))
            ],
            "focus_notes": notes if isinstance(notes, str) else "",
        }
    except Exception as e:
        return _all(f"error: {e}")
