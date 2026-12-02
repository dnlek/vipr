"""OpenAI Chat Completions API (GPT and compatible servers)."""

from __future__ import annotations

import logging
import os
from typing import Any

import requests

from orchestrator import config
from orchestrator.llm_roles import get_api_key_for_provider

from .base import ChatResult

log = logging.getLogger(__name__)

_DEFAULT_MODEL = "gpt-4o-mini"


def _normalize_messages(messages: list[dict]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role") or "user"
        content = m.get("content") or ""
        if role == "tool":
            role = "user"
            content = f"[tool result]\n{content}"
        elif role not in ("system", "user", "assistant"):
            role = "user"
        if m.get("images"):
            content = [
                {"type": "text", "text": str(content)},
                *({"type": "image_url", "image_url": {"url": u}} for u in m["images"]),
            ]
        out.append({"role": role, "content": content})
    return out


def chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    model: str | None,
    think: bool | None = None,
) -> ChatResult:
    del think  # not used for OpenAI
    key = get_api_key_for_provider("openai")
    if not key:
        raise RuntimeError("OpenAI API key missing: set [llm.api_keys] openai=… or OPENAI_API_KEY")
    base = os.environ.get("OPENAI_API_BASE", "https://api.openai.com/v1").rstrip("/")
    m = (model or config.MODEL or _DEFAULT_MODEL).strip()
    url = f"{base}/chat/completions"
    body: dict[str, Any] = {
        "model": m,
        "messages": _normalize_messages(messages),
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=body,
        timeout=900,
    )
    if not resp.ok:
        log.warning("openai error %s: %s", resp.status_code, resp.text[:2000])
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        return ChatResult("")
    msg = choices[0].get("message") or {}
    text = (msg.get("content") or "").strip() if isinstance(msg, dict) else ""
    usage = data.get("usage") or {}
    pt = int(usage.get("prompt_tokens") or 0)
    ct = int(usage.get("completion_tokens") or 0)
    log.debug("openai ← %d chars", len(text))
    return ChatResult(text, pt, ct)


def check() -> bool:
    if not get_api_key_for_provider("openai"):
        log.warning("OpenAI API key missing — cannot use GPT provider (TOML or OPENAI_API_KEY)")
        return False
    return True
