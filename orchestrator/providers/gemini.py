"""Google Gemini generateContent (REST)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import requests

from orchestrator import config
from orchestrator.llm_roles import get_api_key_for_provider

from .base import ChatResult, split_data_uri

log = logging.getLogger(__name__)

# Default when neither config nor call passes a model (1.5 short names often 404 on v1beta now).
_DEFAULT_MODEL = "gemini-2.0-flash"

# Google periodically renames / retires ids; map common old CLI/TOML values to working ones.
_GEMINI_MODEL_ALIASES: dict[str, str] = {
    "gemini-1.5-flash": "gemini-2.0-flash",
    "gemini-1.5-flash-latest": "gemini-2.0-flash",
    "gemini-1.5-flash-8b": "gemini-2.0-flash",
    "gemini-pro": "gemini-2.0-flash",
}


def _normalize_gemini_model_id(raw: str) -> str:
    m = raw.strip()
    if m.startswith("models/"):
        m = m[len("models/") :]
    key = m.lower()
    mapped = _GEMINI_MODEL_ALIASES.get(key)
    if mapped and mapped != m:
        log.info("gemini: remapping model id %r -> %r", raw.strip(), mapped)
        return mapped
    return m


def _build_payload(
    messages: list[dict],
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role") or "user"
        text = str(m.get("content") or "")
        if role == "system":
            system_parts.append(text)
            continue
        gem_role = "model" if role == "assistant" else "user"
        if role == "tool":
            text = f"[tool result]\n{text}"
            gem_role = "user"
        elif role not in ("user", "assistant"):
            gem_role = "user"
        parts: list[dict[str, Any]] = [{"text": text}]
        for u in m.get("images") or []:
            mime, b64 = split_data_uri(u)
            parts.append({"inlineData": {"mimeType": mime, "data": b64}})
        contents.append({"role": gem_role, "parts": parts})
    if not contents:
        contents = [{"role": "user", "parts": [{"text": "(no user messages)"}]}]
    body: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    if system_parts:
        body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    return body


def chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    model: str | None,
    think: bool | None = None,
) -> ChatResult:
    del think
    key = get_api_key_for_provider("google")
    if not key:
        raise RuntimeError(
            "Google/Gemini API key missing: set [llm.api_keys] google=… or GOOGLE_API_KEY"
        )
    m = _normalize_gemini_model_id(model or config.MODEL or _DEFAULT_MODEL)
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{m}:generateContent?key={quote(key, safe='')}"
    )
    body = _build_payload(messages, temperature, max_tokens)
    resp = requests.post(url, json=body, timeout=900)
    if not resp.ok:
        hint = ""
        if resp.status_code == 404:
            hint = (
                " — model id may be retired for v1beta; try `gemini-2.0-flash` or "
                "`GET https://generativelanguage.googleapis.com/v1beta/models?key=...`"
            )
        log.warning("gemini error %s%s: %s", resp.status_code, hint, resp.text[:2000])
    resp.raise_for_status()
    data = resp.json()
    texts: list[str] = []
    for cand in data.get("candidates") or []:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            if isinstance(part, dict) and "text" in part:
                texts.append(str(part["text"]))
    text = "".join(texts).strip()
    usage = data.get("usageMetadata") or {}
    pt = int(usage.get("promptTokenCount") or 0)
    ct = int(usage.get("candidatesTokenCount") or 0)
    log.debug("gemini ← %d chars", len(text))
    return ChatResult(text, pt, ct)


def check() -> bool:
    if not get_api_key_for_provider("google"):
        log.warning("Google/Gemini API key missing — cannot use Gemini provider")
        return False
    return True
