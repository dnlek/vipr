"""Cheap pre-screen: a small model flags suspicious line ranges before full reviews."""

from __future__ import annotations

import logging

from .llm import ollama_chat_json

log = logging.getLogger(__name__)


def triage_diff(diff: str, cfg: dict) -> str | None:
    """Return findings text ("" = nothing suspicious); None when off or on any error."""
    model = ((cfg or {}).get("review") or {}).get("triage_model") or ""
    if not model:
        return None
    try:
        system = (
            "You pre-screen a code diff. List suspicious line ranges (bugs, risky changes).\n"
            'Reply ONLY with JSON: {"findings": [{"file": str, "lines": "a-b", '
            '"severity": "low|medium|high", "note": str}]}. Empty list if nothing.'
        )
        res = ollama_chat_json(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": f"Diff:\n{(diff or '')[:12000]}"},
            ],
            temperature=0.1,
            max_tokens=1024,
            tag="triage",
            model=model,
        )
        findings = res.get("findings") if isinstance(res, dict) else None
        if not isinstance(findings, list):
            return None
        lines = [
            f"- {f.get('file', '?')}:{f.get('lines', '?')} [{f.get('severity', '?')}] "
            f"{f.get('note', '')}"
            for f in findings
            if isinstance(f, dict)
        ]
        return "\n".join(lines)
    except Exception as e:
        log.warning("[triage] %s — treating as off", e)
        return None


def format_triage(text: str) -> str:
    return f"Triage pre-screen (suspicious ranges):\n{text}\n\n" if text else ""


