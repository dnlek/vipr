"""Anthropic Messages API (Claude)."""

from __future__ import annotations

import logging
from typing import Any

import requests

from orchestrator import config
from orchestrator.llm_roles import get_api_key_for_provider

from .base import ChatResult, split_data_uri

log = logging.getLogger(__name__)

_DEFAULT_MODEL = "claude-3-5-sonnet-20241022"
_API = "https://api.anthropic.com/v1/messages"
_API_VERSION = "2023-06-01"


def _split_system_and_messages(
    messages: list[dict],
) -> tuple[str, list[dict[str, Any]]]:
    system_chunks: list[str] = []
    out: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role") or "user"
        content = m.get("content") or ""
        if role == "system":
            system_chunks.append(str(content))
            continue
        if role == "tool":
            out.append(
                {
                    "role": "user",
                    "content": [{"type": "text", "text": f"[tool]\n{content}"}],
                }
            )
            continue
        if role not in ("user", "assistant"):
            role = "user"
        blocks: list[dict[str, Any]] = [{"type": "text", "text": str(content)}]
        for u in m.get("images") or []:
            mime, b64 = split_data_uri(u)
            blocks.append(
                {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}
            )
        out.append({"role": role, "content": blocks})
    return "\n\n".join(system_chunks), out


def chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    model: str | None,
    think: bool | None = None,
) -> ChatResult:
    del think
    key = get_api_key_for_provider("anthropic")
    if not key:
        raise RuntimeError(
            "Anthropic API key missing: set [llm.api_keys] anthropic=… or ANTHROPIC_API_KEY"
        )
    m = (model or config.MODEL or _DEFAULT_MODEL).strip()
    system, api_messages = _split_system_and_messages(messages)
    if not api_messages:
        api_messages = [{"role": "user", "content": [{"type": "text", "text": "(empty)"}]}]
    body: dict[str, Any] = {
        "model": m,
        "max_tokens": max(max_tokens, 1),
        "temperature": temperature,
        "messages": api_messages,
    }
    if system.strip():
        body["system"] = system
    resp = requests.post(
        _API,
        headers={
            "x-api-key": key,
            "anthropic-version": _API_VERSION,
            "content-type": "application/json",
        },
        json=body,
        timeout=900,
    )
    if not resp.ok:
        log.warning("anthropic error %s: %s", resp.status_code, resp.text[:2000])
    resp.raise_for_status()
    data = resp.json()
    parts_out: list[str] = []
    for block in data.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts_out.append(block.get("text") or "")
    text = "".join(parts_out).strip()
    usage = data.get("usage") or {}
    pt = int(usage.get("input_tokens") or 0)
    ct = int(usage.get("output_tokens") or 0)
    log.debug("anthropic ← %d chars", len(text))
    return ChatResult(text, pt, ct)


def check() -> bool:
    if not get_api_key_for_provider("anthropic"):
        log.warning("Anthropic API key missing — cannot use Claude provider")
        return False
    return True
