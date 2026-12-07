# ruff: noqa: E501
"""Picker: queued step ids to launch now (port of the former bash sched, no LLM).

Rules: <= slots-running; none if five/week pct >= cap; skip Files overlapping a
running/already-picked step; a step with no Files runs only when nothing runs/picked.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import claims
from .todo import Step

_RUN_ID = re.compile(r"#[0-9]+ [a-z][0-9]*")


def _num(v, default):
    return default if v is None or v is False else v


def _ov(a: list[str], b: list[str]) -> bool:
    # shortcut: Files overlap by path-prefix match; upgrade if globs are needed.
    return any(x == y or x.startswith(y + "/") or y.startswith(x + "/") for x in a for y in b)


def pick(state: dict, steps: dict[str, Step], root: Path) -> list[str]:
    running = state.get("running") or []
    free = state.get("slots", 0) - len(running)
    u = state.get("usage") or {}
    five, week = u.get("five") or {}, u.get("week") or {}
    hot = _num(five.get("pct"), 0) >= _num(five.get("cap"), 80) or _num(week.get("pct"), 0) >= _num(week.get("cap"), 85)
    if hot or free <= 0:
        return []
    used: list[str] = []
    for r in running:
        # shortcut: a running step's Files known only if its id/desc contains "#N x"; else it only occupies a slot.
        m = _RUN_ID.search(f"{r.get('id')} {r.get('desc')}")
        if not m:
            break  # jq errors on a non-match and stops the stream
        st = steps.get(m.group(0))
        used += st.files if st else []
    # claimed by any session: skip the step itself, and its Files count as used
    held = {k.removeprefix("#").replace(" ", "-"): k for k in steps}
    claimed = {held[c.removeprefix("#").replace(" ", "-")] for c in claims.active(root) if c.removeprefix("#").replace(" ", "-") in held}
    for c in claimed:
        used += steps[c].files
    out: list[str] = []
    for q in state.get("queue") or []:
        if len(out) >= free:
            break
        qid = q["id"]
        if qid in claimed:
            continue
        if (root / ".autopilot" / "gates" / f"{qid.removeprefix('#').replace(' ', '-')}.md").exists():
            continue  # open gate packet -> not retried until cleared
        st = steps.get(qid)
        f = st.files if st else []
        if not f:
            if not running and not out:
                return [qid]
            continue
        if _ov(f, used):
            continue
        out.append(qid)
        used += f
    return out
