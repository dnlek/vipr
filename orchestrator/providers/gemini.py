"""Google Gemini generateContent (REST)."""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

import requests

from orchestrator import config

from .base import ChatResult

log = logging.getLogger(__name__)

_DEFAULT_MODEL = "gemini-1.5-flash"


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
        contents.append({"role": gem_role, "parts": [{"text": text}]})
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
    key = (
        os.environ.get("GOOGLE_API_KEY", "").strip()
        or os.environ.get("GEMINI_API_KEY", "").strip()
    )
    if not key:
        raise RuntimeError("GOOGLE_API_KEY or GEMINI_API_KEY is not set")
    m = (model or config.MODEL or _DEFAULT_MODEL).strip()
    if m.startswith("models/"):
        m = m[len("models/") :]
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{m}:generateContent?key={quote(key, safe='')}"
    )
    body = _build_payload(messages, temperature, max_tokens)
    resp = requests.post(url, json=body, timeout=900)
    if not resp.ok:
        log.warning("gemini error %s: %s", resp.status_code, resp.text[:2000])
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
    if not (
        os.environ.get("GOOGLE_API_KEY", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    ):
        log.warning("GOOGLE_API_KEY / GEMINI_API_KEY not set — cannot use Gemini provider")
        return False
    return True
