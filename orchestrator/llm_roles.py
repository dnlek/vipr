"""Per-role LLM provider/model resolution and loading ``[llm]`` from merged TOML."""

from __future__ import annotations

import logging
import os
from typing import Any

from orchestrator import config

from .providers import normalize_llm_provider_id, resolve_provider_name

log = logging.getLogger(__name__)

_CANONICAL_PROVIDERS = frozenset({"ollama", "openai", "anthropic", "google"})


def parse_prefixed_model(model: str | None) -> tuple[str | None, str]:
    """
    Split ``provider:model_id`` when *provider* is a known backend.

    Only the **first** ``:`` is a separator (Ollama tags may contain further colons).

    Returns ``(canonical_provider_or_none, model_or_full_string)``.
    Unknown heads (e.g. ``qwen:7b``) return ``(None, original)`` so Ollama-style ids work.
    """
    if model is None:
        return None, ""
    raw = str(model).strip()
    if not raw or ":" not in raw:
        return None, raw
    head, _, tail = raw.partition(":")
    head, tail = head.strip(), tail.lstrip()
    if not head or not tail:
        return None, raw
    cand = normalize_llm_provider_id(head)
    if cand in _CANONICAL_PROVIDERS:
        return cand, tail
    return None, raw

# Canonical role keys (TOML may use "executor" as alias for implement)
ROLE_ALIASES: dict[str, str] = {
    "executor": "implement",
    "implementation": "implement",
    "tool-fix": "tool_fix",
    "toolfix": "tool_fix",
    "plan": "planner",
}

# [models] keys that alias [llm.roles.<phase>].model
_MODELS_PHASES = ("plan", "implement", "review")

def normalize_role(role: str | None) -> str | None:
    if not role:
        return None
    r = str(role).strip().lower()
    return ROLE_ALIASES.get(r, r)


def _normalize_roles_table(
    raw: dict[str, Any], models: dict[str, Any] | None = None
) -> dict[str, dict[str, str]]:
    """Normalize ``[llm.roles]``; ``[models] plan|implement|review`` are aliases of
    ``[llm.roles.<phase>].model`` (an explicit role model wins)."""
    out: dict[str, dict[str, str]] = {}
    if not isinstance(raw, dict):
        return out
    items = dict(raw)
    if isinstance(models, dict):
        for phase in _MODELS_PHASES:
            alias = models.get(phase)
            if alias is None or not str(alias).strip():
                continue
            rk = normalize_role(phase) or phase
            cur = items.get(rk) if isinstance(items.get(rk), dict) else items.get(phase)
            if isinstance(cur, dict) and str(cur.get("model") or "").strip():
                continue
            items[rk] = {**(cur if isinstance(cur, dict) else {}), "model": alias}
            if rk != phase:
                items.pop(phase, None)
    for key, val in items.items():
        rk = normalize_role(str(key))
        if not rk or not isinstance(val, dict):
            continue
        entry: dict[str, str] = {}
        p = val.get("provider")
        if p is not None and str(p).strip():
            entry["provider"] = str(p).strip().lower()
        m = val.get("model")
        if m is not None and str(m).strip():
            mp, mn = parse_prefixed_model(str(m).strip())
            if mp:
                entry.setdefault("provider", mp)
                entry["model"] = mn
            else:
                entry["model"] = str(m).strip()
        if entry:
            out[rk] = entry
    return out


def apply_llm_config_section(
    llm_cfg: dict[str, Any] | None,
    *,
    env_provider: str = "",
    models: dict[str, Any] | None = None,
) -> None:
    """
    Apply ``[llm]`` from merged config (user + repo TOML).

    Sets ``config.LLM_PROVIDER``, ``config.LLM_API_KEYS``, ``config.LLM_ROLE_OVERRIDES``.
    """
    if not isinstance(llm_cfg, dict):
        llm_cfg = {}
    prov = str(llm_cfg.get("provider", env_provider or config.LLM_PROVIDER)).strip().lower()
    config.LLM_PROVIDER = prov or config.DEFAULT_LLM_PROVIDER

    emb = llm_cfg.get("embed")
    if not isinstance(emb, dict):
        emb = {}
    config.EMBED_PROVIDER = str(emb.get("provider") or "ollama").strip().lower()
    config.EMBED_MODEL = str(emb.get("model") or config.DEFAULT_EMBED_MODEL).strip()

    api = llm_cfg.get("api_keys")
    if isinstance(api, dict):
        merged = dict(config.LLM_API_KEYS)
        for k, v in api.items():
            if v is None:
                continue
            ks = str(k).strip().lower()
            vs = str(v).strip()
            if ks and vs:
                merged[ks] = vs
        # Allow gemini as alias key for google API key
        if "gemini" in merged and "google" not in merged:
            merged["google"] = merged["gemini"]
        config.LLM_API_KEYS = merged
    roles = llm_cfg.get("roles")
    if not isinstance(roles, dict):
        roles = {}
    if roles or models:
        config.LLM_ROLE_OVERRIDES = _normalize_roles_table(roles, models)

    if config.LLM_ROLE_OVERRIDES:
        parts = []
        for k, v in sorted(config.LLM_ROLE_OVERRIDES.items()):
            inner = ",".join(f"{ik}={v.get(ik)}" for ik in ("provider", "model") if v.get(ik))
            parts.append(f"{k}({inner})" if inner else k)
        log.info("LLM role overrides: %s", "; ".join(parts))


def resolve_effective_llm(
    role: str | None,
    explicit_model: str | None,
) -> tuple[str, str]:
    """
    Return ``(provider_id, model)`` for one LLM call.

    Precedence for **model**: non-empty ``explicit_model`` → role's ``[llm.roles.*].model`` →
    ``PLAN_MODEL`` (when role is planner) → ``config.MODEL``.

    Precedence for **provider**: role's ``[llm.roles.*].provider`` → ``config.LLM_PROVIDER``.
    """
    role_key = normalize_role(role)
    override: dict[str, str] = {}
    if role_key and role_key in (config.LLM_ROLE_OVERRIDES or {}):
        override = dict(config.LLM_ROLE_OVERRIDES[role_key])
    elif role_key == "review_planner" and "review" in (config.LLM_ROLE_OVERRIDES or {}):
        override = dict(config.LLM_ROLE_OVERRIDES["review"])

    raw_prov = (override.get("provider") or "").strip()
    if raw_prov:
        provider = resolve_provider_name(raw_prov)
    elif role_key == "planner" and (getattr(config, "PLAN_LLM_PROVIDER", "") or "").strip():
        provider = resolve_provider_name(getattr(config, "PLAN_LLM_PROVIDER", "").strip())
    else:
        provider = resolve_provider_name(None)

    em = (explicit_model or "").strip() or None
    if em:
        model_out = em
    else:
        rm = (override.get("model") or "").strip() or None
        if rm:
            model_out = rm
        elif role_key == "planner" and (config.PLAN_MODEL or "").strip():
            model_out = (config.PLAN_MODEL or "").strip()
        else:
            model_out = (config.MODEL or "").strip() or config.DEFAULT_MODEL
    return provider, model_out


# Env vars tried after TOML [llm.api_keys] for each canonical provider id
_PROVIDER_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "google": ("GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_AI_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "ollama": (),
}


def get_api_key_for_provider(provider_id: str) -> str:
    """API key from TOML ``[llm.api_keys]`` first, then standard environment variables."""
    pid = normalize_llm_provider_id(provider_id)
    keys = getattr(config, "LLM_API_KEYS", None) or {}
    for lookup in (pid, "gemini" if pid == "google" else ""):
        if not lookup:
            continue
        v = (keys.get(lookup) or "").strip()
        if v:
            return v
    for env in _PROVIDER_ENV_KEYS.get(pid, ()):
        v = os.environ.get(env, "").strip()
        if v:
            return v
    return ""


REASONING_HINT = (
    "You may think step by step inside a <think>...</think> block before the JSON; "
    "the final answer must still be the JSON object."
)

_REASONING_MARKERS = ("qwq", "deepseek-r1", "thinking")


def prompt_variant(model_id: str) -> str:
    """``"reasoning"`` for models that emit <think> blocks, else ``"default"``."""
    m = (model_id or "").lower()
    return "reasoning" if any(k in m for k in _REASONING_MARKERS) else "default"
