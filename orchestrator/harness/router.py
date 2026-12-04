"""Cascade router: order a job's choices to minimise expected cost per accepted output."""

from __future__ import annotations

import hashlib
from itertools import permutations
from typing import Any

MIN_OUTCOMES = 10
EXPLORE = 0.10  # share of tasks that keep the caller's order, so data keeps flowing


def explores(task_id: str) -> bool:
    """Stable per task_id (hashlib, not hash()), so retries keep their order."""
    return hashlib.sha256(task_id.encode()).digest()[0] / 256 < EXPLORE


def _pass_rate(stats: list[dict[str, Any]], kind: str, model: str) -> tuple[float, int] | None:
    for row in stats:
        if row.get("kind") == kind and row.get("model") == model:
            n, wins = row.get("outcomes") or 0, row.get("wins") or 0
            return (wins + 1) / (n + 2), n
    return None


def _expected(seq: tuple[tuple[float, float], ...]) -> float:
    """Expected spend trying (p, c) in order until one is accepted."""
    total, reach = 0.0, 1.0
    for p, c in seq:
        total += reach * c
        reach *= 1 - p
    return total


def order(
    job: Any, stats: list[dict[str, Any]], costs: dict[str, float | None]
) -> tuple[list[dict[str, str]], bool]:
    """Return (choices, routed). Only reorders the caller's own choices."""
    choices = list(job.choices)
    if len(choices) < 2 or explores(job.task_id):
        return choices, False
    info = []
    for ch in choices:
        m = ch.get("model", "")
        pr, c = _pass_rate(stats, job.kind, m), costs.get(m)
        if pr is None or pr[1] < MIN_OUTCOMES or c is None:
            return choices, False
        info.append((pr[0], c))
    # shortcut: brute force over permutations, fine for <= ~6 choices
    def cost(s: tuple[int, ...]) -> float:
        return _expected(tuple(info[i] for i in s))

    best = min(permutations(range(len(choices))), key=cost)
    return [choices[i] for i in best], True
