"""Shared types for LLM provider modules."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ChatResult:
    """Assistant text plus optional usage counts for progress display."""

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
