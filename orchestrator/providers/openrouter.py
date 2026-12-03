"""OpenRouter (OpenAI-compatible) with per-call cost from ``usage.cost``."""

from __future__ import annotations

import logging
from typing import Any

import requests

from orchestrator import config
from orchestrator.llm_roles import get_api_key_for_provider

from .base import ChatResult
from .gpt import _normalize_messages

log = logging.getLogger(__name__)

_URL = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_MODEL = "openai/gpt-4o-mini"
_SESSION = requests.Session()  # keep-alive across calls


def chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    model: str | None,
    think: bool | None = None,
) -> ChatResult:
    del think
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
    )


def check() -> bool:
    if not get_api_key_for_provider("openrouter"):
        log.warning("OpenRouter API key missing — set OPENROUTER_API_KEY")
        return False
    return True
