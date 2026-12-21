"""Pure pilot decisions (no I/O): reviewer choice, auto-pass, sensor yield."""

from __future__ import annotations

import re

from vipr.pilot.todo import Step, _meta

_SIZE = re.compile(r"\(([SML])\b\s*[;,)]")
_RISKY = re.compile(r"\b(words|security|auth)\b")


def reviewer_model(step: Step, risk: str | None = None) -> str:
    """haiku for S steps; sonnet for M/L or tags words/security/auth (SKILL.md step 3).

    shortcut: `risk` unused until #210 g; unknown size counts as M (sonnet).
    """
    m = _SIZE.search(step.text)
    if _RISKY.search(step.text) or not m or m.group(1) != "S":
        return "sonnet"
    return "haiku"


def auto_pass(step: Step, cfg: dict, risk: str | None = None) -> bool:
    """True when a tag on the step is in cfg["auto_pass"] (SKILL.md step 6).

    The preview smoke result stays the tick's call.
    """
    allowed = set(cfg.get("auto_pass") or [])
    # meta parens only: a tag word in the prose must not skip the human review
    return not allowed.isdisjoint(p.strip() for p in _meta(step.text).split(";"))


def yield_update(state: dict | None, sensor: str, outcome: int) -> dict:
    """New state with yield[sensor] = {n, ema}; ema = 0.8*ema + 0.2*outcome, first seeds."""
    new = dict(state or {})
    ys = dict(new.get("yield") or {})
    old = ys.get(sensor)
    if old and old.get("n"):
        ys[sensor] = {"n": old["n"] + 1, "ema": 0.8 * old["ema"] + 0.2 * outcome}
    else:
        ys[sensor] = {"n": 1, "ema": float(outcome)}
    new["yield"] = ys
    return new
