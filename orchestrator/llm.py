"""LLM facade: project docs, chat dispatch across providers, JSON helpers."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from . import config
from . import progress as _progress
from . import usage as _usage
from .llm_parsing import _log_thinking, extract_json, preview_unparsed_response
from .llm_roles import resolve_effective_llm
from .providers import resolve_provider_module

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
    """Top chunks from the local index for *query*; whole project context if no index/hit."""
    from .retrieve import hybrid_search  # lazy: avoid llm <-> index import cycle

    try:
        hits = hybrid_search(Path.cwd(), query, top_k=5)
    except Exception as e:
        log.warning("doc_retrieve: index query failed (%s)", e)
        hits = ""
    return hits or config.PROJECT_CONTEXT


def ollama_chat(
    messages: list[dict],
    temperature: float = 0.3,
    max_tokens: int = 2048,
    model: str | None = None,
    tag: str = "",
    think: bool | None = False,
    role: str | None = None,
    route: dict | None = None,
    schema: dict | None = None,
) -> str:
    """
    Run a chat completion on the configured LLM provider (not only Ollama).

    Name is historical; see ``config.LLM_PROVIDER``, ``[llm]`` in ``.vipr.toml``, and
    ``role`` for per-phase overrides (planner, implement, review, …).
    """
    _usage.check_cap()
    provider_id, effective_model = resolve_effective_llm(role, model)
    mod = resolve_provider_module(provider_id)
    total_chars = sum(len(m.get("content", "")) for m in messages)
    log.debug(
        "llm_chat(%s/%s) → %d message(s) | ~%d tok | temp=%.2f | max_tokens=%d | model=%s",
        provider_id,
        getattr(mod, "__name__", "provider"),
        len(messages),
        total_chars // 4,
        temperature,
        max_tokens,
        effective_model,
    )

    result_holder: list[Any] = [None]
    exc_holder: list[BaseException | None] = [None]

    def _call() -> None:
        try:
            extra = {"route": route} if route else {}
            if schema is not None and getattr(mod, "SUPPORTS_SCHEMA", False):
                extra["format"] = schema
            result_holder[0] = mod.chat(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                model=effective_model,
                think=think,
                **extra,
            )
        except BaseException as exc:
            exc_holder[0] = exc

    label = _progress.phase_label(tag) if tag else "Thinking"
    content = ""
    t0 = time.monotonic()

    def _emit(outcome: str, cr: Any = None) -> None:
        _usage.emit(
            _usage.UsageEvent(
                provider=provider_id,
                model=effective_model or "",
                role=role,
                tag=tag,
                prompt_tokens=getattr(cr, "prompt_tokens", 0) or 0,
                completion_tokens=getattr(cr, "completion_tokens", 0) or 0,
                cached_tokens=getattr(cr, "cached_tokens", 0) or 0,
                cost_usd=getattr(cr, "cost_usd", None),
                duration_ms=int((time.monotonic() - t0) * 1000),
                outcome=outcome,
                served_by=getattr(cr, "provider", "") or "",
                reasoning_tokens=getattr(cr, "reasoning_tokens", 0) or 0,
            )
        )

    with _progress.LiveStatus(label) as status:
        t = threading.Thread(target=_call, daemon=True)
        t.start()
        while t.is_alive():
            t.join(timeout=0.5)
            if config._shutdown:
                raise KeyboardInterrupt
            status.tick()

        if exc_holder[0] is not None:
            _emit("error")
            raise exc_holder[0]

        if result_holder[0] is not None:
            cr = result_holder[0]
            content = cr.text
            status.finish(prompt=cr.prompt_tokens, compl=cr.completion_tokens)
            _emit("ok", cr)
        else:
            status.finish()
            _emit("ok")

    log.debug("llm_chat ← %d chars", len(content))
    return content


def check_llm() -> bool:
    """Verify connectivity / credentials for the active ``LLM_PROVIDER``."""
    return resolve_provider_module().check()


def check_ollama() -> bool:
    """Alias for :func:`check_llm` (name kept for backward compatibility)."""
    return check_llm()


def ollama_chat_json(
    messages: list[dict],
    temperature: float = 0.2,
    max_tokens: int = 8192,
    tag: str = "llm",
    model: str | None = None,
    role: str | None = None,
    schema: dict | None = None,
) -> Any:
    raw = ollama_chat(
        messages,
        temperature,
        max_tokens=max_tokens,
        model=model,
        tag=tag,
        think=False,
        role=role,
        schema=schema,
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
        role=role,
        schema=schema,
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
