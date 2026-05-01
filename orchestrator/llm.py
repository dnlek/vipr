import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

import requests

from . import config
from . import progress as _progress

log = logging.getLogger(__name__)


def load_project_docs(tasks_path: Path, work_dir: Path) -> str:
    docs = []
    seen: set[Path] = set()
    for search_dir in [tasks_path.parent.resolve(), work_dir]:
        for name in config.DOC_FILES:
            p = (search_dir / name).resolve()
            if p not in seen and p.exists():
                seen.add(p)
                docs.append(f"=== {name} ===\n{p.read_text()}")
                log.info("Loaded project doc: %s", p)
    if not docs:
        log.info("No project docs found (ARCHITECTURE.md etc.) — proceeding without context")
    return "\n\n".join(docs)


def doc_retrieve(query: str) -> str:
    return config.PROJECT_CONTEXT


def _assistant_text_from_ollama_chat_response(data: dict) -> str:
    """
    Read assistant text from Ollama /api/chat JSON.

    Thinking models (e.g. Qwen3) may fill message.thinking and leave message.content
    empty; merge so agent JSON loops and structured calls still see text.
    """
    msg = data.get("message") or {}
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content") or ""
    thinking = msg.get("thinking") or ""
    if content.strip():
        return content
    if thinking.strip():
        log.warning(
            "ollama_chat: message.content empty but message.thinking has %d chars — "
            "using thinking as assistant text (request uses think:false to prefer content)",
            len(thinking),
        )
        return thinking
    return content or ""


def ollama_chat(
    messages: list[dict],
    temperature: float = 0.3,
    max_tokens: int = 2048,
    model: str | None = None,
    tag: str = "",
    think: bool | None = False,
) -> str:
    effective_model = model or config.MODEL
    total_chars = sum(len(m.get("content", "")) for m in messages)
    log.debug(
        "ollama_chat → %d message(s) | ~%d tok | temp=%.2f | max_tokens=%d | model=%s",
        len(messages), total_chars // 4, temperature, max_tokens, effective_model,
    )

    result_holder: list[Any] = [None]
    exc_holder: list[BaseException | None] = [None]

    def _call() -> None:
        try:
            payload: dict[str, Any] = {
                "model": effective_model,
                "messages": messages,
                "stream": False,
                "options": {
                    "temperature": temperature,
                    "num_ctx": 32768,
                    "num_predict": max_tokens,
                },
            }
            if think is not None:
                payload["think"] = think
            resp = requests.post(
                f"{config.OLLAMA_URL}/api/chat",
                json=payload,
                timeout=900,
            )
            resp.raise_for_status()
            result_holder[0] = resp.json()
        except BaseException as exc:
            exc_holder[0] = exc

    label = _progress.phase_label(tag) if tag else "Thinking"
    content = ""
    prompt_tokens = 0
    compl_tokens = 0

    with _progress.LiveStatus(label) as status:
        t = threading.Thread(target=_call, daemon=True)
        t.start()
        while t.is_alive():
            t.join(timeout=0.5)
            if config._shutdown:
                raise KeyboardInterrupt
            status.tick()

        if exc_holder[0] is not None:
            raise exc_holder[0]

        if result_holder[0] is not None:
            data = result_holder[0]
            content = _assistant_text_from_ollama_chat_response(data)
            prompt_tokens = int(data.get("prompt_eval_count") or 0)
            compl_tokens = int(data.get("eval_count") or 0)
            if not content.strip():
                if max_tokens > 0 and compl_tokens >= max_tokens - 2:
                    log.warning(
                        "ollama_chat: empty assistant text with eval_count=%d near num_predict=%d — "
                        "completion may be truncated; increase max_tokens for this call",
                        compl_tokens,
                        max_tokens,
                    )
                log.warning(
                    "ollama_chat: assistant text still empty; response keys=%s message=%r",
                    list(data.keys())[:24],
                    data.get("message"),
                )

        status.finish(prompt=prompt_tokens, compl=compl_tokens)

    log.debug("ollama_chat ← %d chars", len(content))
    return content


def check_ollama() -> bool:
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
        available = [m["name"] for m in r.json().get("models", [])]
        if config.MODEL not in available:
            log.warning(
                "Model '%s' not in Ollama — will be pulled on first use. Available: %s",
                config.MODEL,
                available,
            )
    except Exception:
        log.exception("Cannot reach Ollama at %s", config.OLLAMA_URL)
        return False
    return True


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
    # Models often emit prose / chain-of-thought before the JSON object.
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


def ollama_chat_json(
    messages: list[dict],
    temperature: float = 0.2,
    max_tokens: int = 8192,
    tag: str = "llm",
    model: str | None = None,
) -> Any:
    raw = ollama_chat(
        messages, temperature, max_tokens=max_tokens, model=model, tag=tag, think=False
    )
    _log_thinking(raw, tag)
    result = extract_json(raw)
    if result is not None:
        return result
    log.warning("[%s] response did not parse as JSON — retrying with strict reminder", tag)
    log.warning("[%s] unparsed raw (preview):\n%s", tag, preview_unparsed_response(raw))
    retry_messages = [
        *messages,
        {"role": "assistant", "content": raw},
        {"role": "user", "content": "Reply with ONLY the JSON object. Start with { end with }."},
    ]
    raw2 = ollama_chat(
        retry_messages,
        temperature=0.0,
        max_tokens=max_tokens,
        model=model,
        tag=tag,
        think=False,
    )
    _log_thinking(raw2, tag)
    result2 = extract_json(raw2)
    if result2 is not None:
        return result2
    log.warning("[%s] JSON parse failed again after retry", tag)
    log.warning("[%s] second unparsed raw (preview):\n%s", tag, preview_unparsed_response(raw2))
    return None


def _parse_plain_review(raw: str, perspective: dict) -> dict:
    return {
        "perspective": perspective["name"],
        "score": 0,
        "action_items": [],
        "verdict": "approve",
        "summary": "Could not parse review",
    }


def classify_diff(diff: str) -> list[dict]:
    return config.PERSPECTIVES[:]
