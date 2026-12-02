"""Vision review: before/after screenshots + issue text -> JSON verdict."""

from __future__ import annotations

from .llm import ollama_chat
from .llm_parsing import extract_json

_PROMPT = (
    "You review a UI change. Issue:\n{issue}\n\n"
    "The first {nb} image(s) are BEFORE the change, the remaining {na} are AFTER. "
    'Reply with ONLY JSON: {{"fixed": true|false, "regressions": [str], "summary": str}} '
    "where fixed = the issue is visibly fixed in AFTER, regressions = visible new problems."
)


def _uris(shots: list[dict]) -> list[str]:
    return [s["url"] for s in shots if str(s.get("url", "")).startswith("data:image")]


def vision_verdict(issue_text: str, before: list[dict], after: list[dict]) -> dict:
    """``fixed`` is None when there is nothing to look at or the reply is unparseable."""
    b, a = _uris(before), _uris(after)
    out: dict = {"fixed": None, "regressions": [], "summary": ""}
    if not a:
        return out
    raw = ollama_chat(
        [{
            "role": "user",
            "content": _PROMPT.format(issue=issue_text, nb=len(b), na=len(a)),
            "images": b + a,
        }],
        temperature=0.0,
        max_tokens=512,
        tag="vision",
        role="vision",
    )
    data = extract_json(raw or "")
    if not isinstance(data, dict) or not isinstance(data.get("fixed"), bool):
        return out
    regs = data.get("regressions")
    out["fixed"] = data["fixed"]
    out["regressions"] = [str(r) for r in regs] if isinstance(regs, list) else []
    out["summary"] = str(data.get("summary") or "")
    return out
