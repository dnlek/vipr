"""Ordered choices with fallback: try each choice, pass on outages, stop on caller errors."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from orchestrator import usage
from orchestrator.harness.job import Job, Result

_ROUTING = re.compile(r"endpoint|provider|price", re.I)


def _status_body(e: BaseException) -> tuple[int | None, str]:
    """HTTP status (0 = connection error, None = not an HTTP failure) and body of `e`."""
    resp = getattr(e, "response", None)
    if resp is not None and getattr(resp, "status_code", None) is not None:
        return int(resp.status_code), str(getattr(resp, "text", "") or "")
    try:
        import requests

        if isinstance(e, requests.ConnectionError | requests.Timeout):
            return 0, str(e)
    except ImportError:  # pragma: no cover
        pass
    if isinstance(e, ConnectionError | TimeoutError):
        return 0, str(e)
    return None, ""


def passes_on(e: BaseException) -> bool:
    """Port of `passesOn` (ultrafactory customer-consumer/openrouter.ts)."""
    status, body = _status_body(e)
    if status is None:
        return False
    return (
        status in (0, 404, 408, 429)
        or status >= 500
        or (status == 400 and bool(_ROUTING.search(body)))
    )


def run_choices(job: Job, call: Callable[[dict[str, str]], str]) -> Result:
    """Call each choice in order; every attempt lands in Result.calls."""
    calls: list[dict[str, Any]] = []

    def sink(ev: usage.UsageEvent) -> None:
        calls.append(
            {
                "model": ev.model,
                "provider": ev.served_by or ev.provider,
                "tokens_in": ev.prompt_tokens,
                "tokens_out": ev.completion_tokens,
                "cached": ev.cached_tokens,
                "reasoning": ev.reasoning_tokens,
                "cost_usd": ev.cost_usd,
                "ms": ev.duration_ms,
                "outcome": ev.outcome,
            }
        )

    last = "no choices"
    prev = usage._sink
    usage.set_sink(sink)
    try:
        for choice in job.choices:
            n = len(calls)
            try:
                text = call(choice)
            except usage.BudgetExceeded as e:
                _mark(calls, n, choice, "error")
                return Result(ok=False, calls=calls, error=_err(e))
            except Exception as e:
                _mark(calls, n, choice, "error")
                last = str(e)
                if passes_on(e):
                    continue
                return Result(ok=False, calls=calls, error=_err(e))
            if text and text.strip():
                _mark(calls, n, choice, "ok")
                return Result(ok=True, text=text, calls=calls)
            _mark(calls, n, choice, "empty")
            last = "empty reply"
    finally:
        usage.set_sink(prev)
    return Result(ok=False, calls=calls, error={"code": "provider_error", "message": last})


def _err(e: BaseException) -> dict[str, str]:
    return {"code": "provider_error", "message": str(e)}


def _mark(calls: list[dict[str, Any]], n: int, choice: dict[str, str], outcome: str) -> None:
    """Make sure attempt n has exactly one call row carrying `outcome`."""
    if len(calls) == n:
        calls.append({"model": choice.get("model", ""), "provider": choice.get("provider", "")})
    calls[-1]["outcome"] = outcome
