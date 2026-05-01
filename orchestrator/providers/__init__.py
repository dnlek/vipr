"""LLM backends: Ollama (local), OpenAI (GPT), Anthropic (Claude), Google (Gemini)."""

from __future__ import annotations

import logging
from types import ModuleType

from orchestrator import config

log = logging.getLogger(__name__)


def resolve_provider_name() -> str:
    raw = (getattr(config, "LLM_PROVIDER", None) or "ollama").strip().lower()
    aliases = {
        "gpt": "openai",
        "openai": "openai",
        "oai": "openai",
        "claude": "anthropic",
        "anthropic": "anthropic",
        "gemini": "google",
        "google": "google",
        "genai": "google",
        "ollama": "ollama",
        "local": "ollama",
    }
    return aliases.get(raw, raw)


def resolve_provider_module() -> ModuleType:
    name = resolve_provider_name()
    if name == "ollama":
        from . import ollama as mod

        return mod
    if name == "openai":
        from . import gpt as mod

        return mod
    if name == "anthropic":
        from . import anthropic as mod

        return mod
    if name == "google":
        from . import gemini as mod

        return mod
    log.warning("Unknown LLM_PROVIDER %r — falling back to ollama", name)
    from . import ollama as mod

    return mod
