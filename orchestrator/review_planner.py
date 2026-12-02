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
            'Reply ONLY with JSON: {"perspectives": [names], "priority_files": [paths], '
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
            "priority_files": [f for f in files if isinstance(f, str)],
            "focus_notes": notes if isinstance(notes, str) else "",
        }
    except Exception as e:
        return _all(f"error: {e}")
