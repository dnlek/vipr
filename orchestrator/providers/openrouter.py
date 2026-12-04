"""OpenRouter (OpenAI-compatible) with per-call cost from ``usage.cost``."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from orchestrator import config, usage
from orchestrator.llm_roles import get_api_key_for_provider

from .base import ChatResult
from .gpt import _normalize_messages
from .ollama import EMBED_BATCH

log = logging.getLogger(__name__)

_URL = "https://openrouter.ai/api/v1/chat/completions"
_EMBED_URL = "https://openrouter.ai/api/v1/embeddings"
_DEFAULT_MODEL = "openai/gpt-4o-mini"
_DEFAULT_EMBED_MODEL = "openai/text-embedding-3-small"
_SESSION = requests.Session()  # keep-alive across calls


def chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    model: str | None,
    think: bool | None = None,
    route: dict[str, Any] | None = None,
) -> ChatResult:
    """`route`: OpenRouter provider prefs (order, allow_fallbacks, sort, ignore, max_price)."""
    key = get_api_key_for_provider("openrouter")
    if not key:
        raise RuntimeError(
            "OpenRouter API key missing: set [llm.api_keys] openrouter=… or OPENROUTER_API_KEY"
        )
    body: dict[str, Any] = {
        "model": (model or config.MODEL or _DEFAULT_MODEL).strip(),
        "messages": _normalize_messages(messages),
        "temperature": temperature,
        "max_tokens": max_tokens,
        "usage": {"include": True},
    }
    if route:
        body["provider"] = route
    if not think:
        body["reasoning"] = {"enabled": False}
    resp = _SESSION.post(
        _URL,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=body,
        timeout=900,
    )
    if not resp.ok:
        log.warning("openrouter error %s: %s", resp.status_code, resp.text[:2000])
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        return ChatResult("")
    msg = choices[0].get("message") or {}
    text = (msg.get("content") or "").strip() if isinstance(msg, dict) else ""
    usage = data.get("usage") or {}
    cost = usage.get("cost")
    details = usage.get("prompt_tokens_details") or {}
    return ChatResult(
        text,
        int(usage.get("prompt_tokens") or 0),
        int(usage.get("completion_tokens") or 0),
        cost_usd=float(cost) if cost is not None else None,
        cached_tokens=int(details.get("cached_tokens") or 0),
        provider=str(data.get("provider") or ""),
        reasoning_tokens=int(
            (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        ),
    )


def embed(texts: list[str], *, model: str | None = None) -> list[list[float]]:
    """Embed *texts* via ``/api/v1/embeddings`` in batches; emits one usage event with cost."""
    key = get_api_key_for_provider("openrouter")
    if not key:
        raise RuntimeError(
            "OpenRouter API key missing: set [llm.api_keys] openrouter=… or OPENROUTER_API_KEY"
        )
    m = (model or _DEFAULT_EMBED_MODEL).strip()
    out: list[list[float]] = []
    tokens, cost, t0, outcome = 0, None, time.monotonic(), "error"
    try:
        for i in range(0, len(texts), EMBED_BATCH):
            batch = texts[i : i + EMBED_BATCH]
            resp = _SESSION.post(
                _EMBED_URL,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={"model": m, "input": batch, "usage": {"include": True}},
                timeout=120,
            )
            resp.raise_for_status()
            data = resp.json()
            rows = sorted(data.get("data") or [], key=lambda r: r.get("index", 0))
            if len(rows) != len(batch):
                raise ValueError("openrouter /embeddings returned unexpected data")
            out.extend([float(x) for x in r["embedding"]] for r in rows)
            u = data.get("usage") or {}
            tokens += int(u.get("prompt_tokens") or 0)
            if u.get("cost") is not None:
                cost = (cost or 0.0) + float(u["cost"])
        outcome = "ok"
        return out
    finally:
        usage.emit(
            usage.UsageEvent(
                provider="openrouter",
                model=m,
                role=None,
                tag="embed",
                prompt_tokens=tokens,
                completion_tokens=0,
                cached_tokens=0,
                cost_usd=cost,
                duration_ms=int((time.monotonic() - t0) * 1000),
                outcome=outcome,
            )
        )


def check() -> bool:
    if not get_api_key_for_provider("openrouter"):
        log.warning("OpenRouter API key missing — set OPENROUTER_API_KEY")
        return False
    return True
