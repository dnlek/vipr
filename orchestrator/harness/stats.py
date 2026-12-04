"""Aggregate the call log: per kind x model (or arm) calls, pass rate, cost, estimate error."""

from __future__ import annotations

import statistics
import time
from typing import Any

from orchestrator.harness.store import _connect, resolve_path

_SQL = """
SELECT c.kind, c.{by}, c.cost_usd, c.estimate_usd, o.ok
FROM calls c LEFT JOIN outcomes o ON o.task_id = c.task_id AND o.attempt = c.attempt
WHERE c.ts >= ?
"""


def _pct(xs: list[float], q: float) -> float | None:
    """Linear-interpolated percentile of a non-empty sorted list."""
    if not xs:
        return None
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def stats(db: str | None, days: float = 30, by: str = "model") -> list[dict[str, Any]]:
    if by not in ("model", "arm"):
        raise ValueError(f"by must be model or arm, not {by!r}")
    conn = _connect(resolve_path(db))
    rows = conn.execute(_SQL.format(by=by), (time.time() - days * 86400,)).fetchall()
    groups: dict[tuple[Any, Any], list[tuple[Any, ...]]] = {}
    for r in rows:
        groups.setdefault((r[0], r[1]), []).append(r)
    out = []
    for (kind, key), rs in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
        costs = sorted(r[2] or 0.0 for r in rs)
        total = sum(costs)
        joined = [r[4] for r in rs if r[4] is not None]
        accepted = sum(1 for ok in joined if ok)
        errs = [(r[2] - r[3]) / r[2] for r in rs if r[3] is not None and r[2]]
        out.append(
            {
                "kind": kind,
                by: key,
                "calls": len(rs),
                "outcomes": len(joined),
                "wins": accepted,
                "pass_rate": accepted / len(joined) if joined else None,
                "cost_p50": _pct(costs, 0.5),
                "cost_p90": _pct(costs, 0.9),
                "total_cost": total,
                "cost_per_accepted": total / accepted if accepted else None,
                "estimate_error": statistics.median(errs) if errs else None,
            }
        )
    return out
