"""Ollama local LLM provider (/api/chat)."""

from __future__ import annotations

import logging
from typing import Any

import requests

from orchestrator import config

from .base import ChatResult, split_data_uri

log = logging.getLogger(__name__)

EMBED_BATCH = 32
SUPPORTS_SCHEMA = True  # chat() accepts format= (JSON Schema) for constrained output


def embed(texts: list[str], *, model: str) -> list[list[float]]:
    """Embed *texts* with *model* via Ollama ``/api/embed``, in batches of ``EMBED_BATCH``."""
    out: list[list[float]] = []
    url = f"{config.OLLAMA_URL.rstrip('/')}/api/embed"
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i : i + EMBED_BATCH]
        r = requests.post(url, json={"model": model, "input": batch}, timeout=120)
        r.raise_for_status()
        embs = r.json().get("embeddings")
        if not isinstance(embs, list) or len(embs) != len(batch):
            raise ValueError("ollama /api/embed returned unexpected embeddings")
        out.extend([float(x) for x in e] for e in embs)
    return out


def _assistant_text_from_chat_response(data: dict) -> str:
    """
    Read assistant text from Ollama /api/chat JSON.

    Thinking models (e.g. Qwen3) may fill message.thinking and leave message.content
    empty; merge so agent JSON loops and structured calls still see text.
    """
    msg = data.get("message") or {}
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content") or ""
    thinking = msg.get("thinking") or ""
    if content.strip():
        return content
    if thinking.strip():
        log.warning(
            "ollama: message.content empty but message.thinking has %d chars — "
            "using thinking as assistant text (request uses think:false to prefer content)",
            len(thinking),
        )
        return thinking
    return content or ""


def _with_raw_images(messages: list[dict]) -> list[dict]:
    """Ollama wants bare base64 in ``images``; callers pass data URIs."""
    return [
        {**m, "images": [split_data_uri(u)[1] for u in m["images"]]} if m.get("images") else m
        for m in messages
    ]


def chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    model: str | None,
    think: bool | None = None,
    format: dict | None = None,
) -> ChatResult:
    effective_model = model or config.MODEL
    payload: dict[str, Any] = {
        "model": effective_model,
        "messages": _with_raw_images(messages),
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_ctx": 32768,
            "num_predict": max_tokens,
        },
    }
    if think is not None:
        payload["think"] = think
    if format is not None:
        payload["format"] = format
    resp = requests.post(
        f"{config.OLLAMA_URL}/api/chat",
        json=payload,
        timeout=900,
    )
    resp.raise_for_status()
    data = resp.json()
    content = _assistant_text_from_chat_response(data)
    prompt_tokens = int(data.get("prompt_eval_count") or 0)
    compl_tokens = int(data.get("eval_count") or 0)
    if not content.strip():
        if max_tokens > 0 and compl_tokens >= max_tokens - 2:
            log.warning(
                "ollama: empty assistant text with eval_count=%d near num_predict=%d — "
                "completion may be truncated; increase max_tokens for this call",
                compl_tokens,
                max_tokens,
            )
        log.warning(
            "ollama: assistant text still empty; response keys=%s message=%r",
            list(data.keys())[:24],
            data.get("message"),
        )
    log.debug("ollama ← %d chars", len(content))
    return ChatResult(content, prompt_tokens, compl_tokens)


def check() -> bool:
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
        available = [m["name"] for m in r.json().get("models", [])]
        if config.MODEL not in available:
            log.warning(
                "Model '%s' not in Ollama — will be pulled on first use. Available: %s",
                config.MODEL,
                available,
            )
    except Exception:
        log.exception("Cannot reach Ollama at %s", config.OLLAMA_URL)
        return False
    return True
