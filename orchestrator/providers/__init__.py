"""LLM backends: Ollama (local), OpenAI (GPT), Anthropic (Claude), Google (Gemini)."""

from __future__ import annotations

import logging
from types import ModuleType

from orchestrator import config

log = logging.getLogger(__name__)

# Single source for provider id normalization (TOML, CLI, env)
PROVIDER_ALIASES: dict[str, str] = {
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
    "openrouter": "openrouter",
    "claude-cli": "claude-cli",
    "claude_cli": "claude-cli",
    "claude-code": "claude-cli",
}

_CANONICAL = frozenset({"ollama", "openai", "anthropic", "google", "openrouter", "claude-cli"})


def normalize_llm_provider_id(raw: str) -> str:
    r = (raw or "").strip().lower()
    if not r:
        return "ollama"
    return PROVIDER_ALIASES.get(r, r)


def resolve_provider_name(explicit: str | None = None) -> str:
    """Canonical provider id for API dispatch (ollama | openai | anthropic | google)."""
    if explicit is not None and str(explicit).strip():
        base = str(explicit).strip()
    else:
        base = getattr(config, "LLM_PROVIDER", None) or "ollama"
    n = normalize_llm_provider_id(str(base))
    if n not in _CANONICAL:
        log.warning("Unknown LLM provider %r — falling back to ollama", n)
        return "ollama"
    return n


def resolve_provider_module(explicit_provider: str | None = None) -> ModuleType:
    name = resolve_provider_name(explicit_provider)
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
    if name == "openrouter":
        from . import openrouter as mod

        return mod
    if name == "claude-cli":
        from . import claude_cli as mod

        return mod
    from . import ollama as mod

    return mod
