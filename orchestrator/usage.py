"""Usage sink: per-LLM-call events pushed to an optional callback (no ledger here)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class UsageEvent:
    provider: str
    model: str
    role: str | None
    tag: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    cost_usd: float | None
    duration_ms: int
    outcome: str  # "ok" | "error"
    served_by: str = ""  # upstream provider behind `provider` (OpenRouter routing)
    reasoning_tokens: int = 0


_lock = threading.Lock()
_sink: Callable[[UsageEvent], None] | None = None
_total = 0.0


def set_sink(fn: Callable[[UsageEvent], None] | None) -> None:
    global _sink
    _sink = fn


class BudgetExceeded(RuntimeError):
    """Run cost reached the per-run USD cap."""


_cap: float | None = None


def set_cap(usd: float | None) -> None:
    global _cap
    _cap = usd


def check_cap() -> None:
    cap = _cap
    if cap is not None and _total >= cap:
        raise BudgetExceeded(f"USD cap {cap:.4f} reached (spent {_total:.4f})")


def total_cost_usd() -> float:
    return _total


def reset() -> None:
    """Zero the running total and clear the cap (a fresh run starts uncapped)."""
    global _total, _cap
    with _lock:
        _total = 0.0
        _cap = None


def emit(ev: UsageEvent) -> None:
    """Accumulate cost (always) and forward to the sink if set."""
    global _total
    if ev.cost_usd:
        with _lock:
            _total += ev.cost_usd
    sink = _sink
    if sink is not None:
        sink(ev)
