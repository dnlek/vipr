"""Usage windows from .autopilot/usage.json (ports of pct()/reset_in() in autopilot.sh)."""

from __future__ import annotations

import math


def pct(usage: dict | None, key: str, now: int) -> float:
    """Utilisation % of window `key` (five_hour | seven_day); stale (reset passed) is 0."""
    w = (usage or {}).get(key) or {}
    if (w.get("resetsAt") or 0) > now:
        return math.floor((w.get("utilization") or 0) * 1000) / 10
    return 0


def reset_in(usage: dict | None, key: str, now: int) -> int:
    """Seconds until window `key` resets, plus 5. usage None (file unreadable) -> 3600."""
    if usage is None:
        return 3600
    w = usage.get(key) or {}
    return int((w.get("resetsAt") or now) - now + 5)
