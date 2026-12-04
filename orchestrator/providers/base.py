"""Shared types for LLM provider modules."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ChatResult:
    """Assistant text plus optional usage counts for progress display."""

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float | None = None
    cached_tokens: int = 0
    provider: str = ""  # upstream that served the call (OpenRouter)
    reasoning_tokens: int = 0


def split_data_uri(uri: str) -> tuple[str, str]:
    """``data:image/png;base64,XXX`` -> (``image/png``, ``XXX``); bare base64 -> png."""
    if uri.startswith("data:") and "," in uri:
        head, b64 = uri.split(",", 1)
        return head[5:].split(";")[0] or "image/png", b64
    return "image/png", uri
