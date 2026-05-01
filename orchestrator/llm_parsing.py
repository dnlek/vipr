"""JSON extraction and thinking-block handling (provider-agnostic)."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

log = logging.getLogger(__name__)

_THINKING_BLOCK_PATTERNS = (
    r"<think>([\s\S]*?)</think>",
    r"<redacted_reasoning>([\s\S]*?)</redacted_reasoning>",
    r"<thinking>([\s\S]*?)</thinking>",
)


def _strip_thinking_markers(text: str) -> str:
    """Remove common model reasoning wrappers before JSON parsing or previews."""
    out = text
    for pat in _THINKING_BLOCK_PATTERNS:
        out = re.sub(pat, "", out, flags=re.IGNORECASE)
    return out


def _log_thinking(raw: str, tag: str) -> None:
    if not raw:
        return
    logged = False
    for pat in _THINKING_BLOCK_PATTERNS:
        for block in re.findall(pat, raw, flags=re.IGNORECASE):
            block = block.strip()
            if not block:
                continue
            lines = block.splitlines()
            total = len(lines)
            shown = lines[:40]
            preview = "\n".join(f"  │ {line}" for line in shown)
            suffix = f"\n  │ … ({total - 40} more lines)" if total > 40 else ""
            log.info("  [%s] thinking (%d lines):\n%s%s", tag, total, preview, suffix)
            logged = True
    if logged:
        return
    stripped = _strip_thinking_markers(raw).lstrip()
    if not stripped:
        return
    json_starts = [i for i in (stripped.find("{"), stripped.find("[")) if i >= 0]
    first_json = min(json_starts) if json_starts else -1
    if first_json > 120:
        preamble = stripped[:first_json].strip()
        if len(preamble) < 80:
            return
        one = " ".join(preamble.split())
        if len(one) > 1600:
            one = one[:800] + " … " + one[-400:]
        log.info(
            "  [%s] text before JSON (%d chars; no thinking tags — preamble):\n  │ %s",
            tag,
            first_json,
            one,
        )


def preview_unparsed_response(raw: str, max_chars: int = 6000) -> str:
    """Strip thinking blocks and truncate for logs when model output is not valid JSON."""
    if not raw:
        return "(empty response)"
    text = _strip_thinking_markers(raw).strip()
    if not text:
        return "(empty after stripping thinking blocks)"
    if len(text) <= max_chars:
        return text
    half = max_chars // 2
    return (
        text[:half]
        + f"\n... [{len(text)} chars total, log truncated] ...\n"
        + text[-half:]
    )


def _repair_common_json_typos(text: str) -> str:
    """
    Fix frequent LLM mistakes that look like JSON but fail json.loads.

    Example: `{tool": "x"}` is missing the opening quote before the first key — must be
    `{"tool": "x"}`.
    """
    return re.sub(
        r"^(\s*)\{\s*([A-Za-z_]\w*)\"(\s*:)",
        r'\1{"\2"\3',
        text,
        count=1,
        flags=re.MULTILINE,
    )


def _balanced_brace_slice(text: str, open_ch: str, close_ch: str) -> str | None:
    """First JSON object or array slice with balanced delimiters (strings honor escapes)."""
    start = text.find(open_ch)
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
                continue
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
    return None


def extract_json(raw: str) -> Any | None:
    if not raw:
        return None
    text = _repair_common_json_typos(_strip_thinking_markers(raw).strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    for slicer in (("{", "}"), ("[", "]")):
        cand = _balanced_brace_slice(text, slicer[0], slicer[1])
        if not cand:
            continue
        cand = _repair_common_json_typos(cand)
        try:
            return json.loads(cand)
        except json.JSONDecodeError:
            continue

    for pattern in [
        r"```(?:json)?\s*([\s\S]*?)```",
        r"(\{[\s\S]*\})",
        r"(\[[\s\S]*\])",
    ]:
        m = re.search(pattern, text)
        if m:
            try:
                return json.loads(_repair_common_json_typos(m.group(1).strip()))
            except json.JSONDecodeError:
                continue
    return None
