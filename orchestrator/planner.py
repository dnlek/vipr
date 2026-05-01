import logging
from typing import Any

from . import config
from .llm import ollama_chat_json
from .llm_roles import resolve_effective_llm

log = logging.getLogger(__name__)

_TOOLS_SUFFIX = "\n\nUse tools to inspect relevant files before producing the plan JSON."

# When the task is informational only (explain, list, describe) and must NOT change the repo:
INTENT_ANSWER_QUESTION = "answer_question"

PLAN_SYSTEM = """\
You are a software planner. Describe intent and per-file work as structured JSON. Do NOT write
implementation code in the plan. Keep string values concise (no long prose paragraphs).

Return ONLY a valid JSON object:
{
  "intent": "modify_code",
  "summary": "One or two sentences on what to achieve.",
  "targets": [
    {
      "path": "relative/path.py",
      "action": "create_or_update",
      "instructions": [
        "Imperative line describing a concrete change",
        "Another discrete step for this file"
      ]
    }
  ],
  "context_chunks": [
    {"path": "relative/example.py", "chunk_index": 0}
  ]
}

Rules:
- "intent": short label for the kind of work. Use ``modify_code``, ``add_tests``, ``refactor``,
  etc. when the task requires **editing** the repository. Use ``answer_question`` when the task is
  **informational only** (explain how something works, list options, describe behavior, answer
  "what/where/how/why" **without** changing code or adding files). For ``answer_question``:
  set ``targets`` to [] or optional paths **only as reading hints** (no create/update work);
  ``context_chunks`` may point at relevant slices to cite.
- "summary": required high-level description the implementer reads first.
- "targets": each entry is one file to create or change. Use repo-relative paths from repo_map /
  tools only (do not invent paths). Omit or use [] when intent is ``answer_question``.
- "action": one of ``create`` (new file), ``update`` (existing file only), ``create_or_update``.
  Use ``update`` only when the path already exists.
- "instructions": ordered list of imperative steps scoped to that file (roughly 1-12 strings each
  under 160 characters).
- "context_chunks": optional ``{path, chunk_index}`` entries (vipr index); fill via get_chunks /
  vector_search so chunk_index is valid.
- Prefer **get_chunks** and **vector_search** before **get_code** so you do not invent contents.
"""

def _empty_plan() -> dict[str, Any]:
    """Fresh plan dict (new list instances)."""
    return {"intent": "", "summary": "", "targets": [], "context_chunks": []}

_ALLOWED_TARGET_ACTIONS = frozenset({"create", "update", "create_or_update"})


def _normalize_plan_path(raw: object) -> str:
    return str(raw).replace("\\", "/").strip().lstrip("./")


def _parse_plan_targets(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = _normalize_plan_path(item.get("path", ""))
        if not path:
            continue
        action = str(item.get("action", "update")).strip() or "update"
        if action not in _ALLOWED_TARGET_ACTIONS:
            action = "update"
        instr_raw = item.get("instructions")
        if isinstance(instr_raw, list):
            instructions = [str(x).strip() for x in instr_raw if str(x).strip()]
        elif isinstance(instr_raw, str) and instr_raw.strip():
            instructions = [instr_raw.strip()]
        else:
            instructions = []
        out.append({"path": path, "action": action, "instructions": instructions})
    return out


def _parse_plan_context_chunks(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = _normalize_plan_path(item.get("path", ""))
        if not path:
            continue
        try:
            idx = int(item.get("chunk_index", 0))
        except (TypeError, ValueError):
            idx = 0
        if idx < 0:
            idx = 0
        out.append({"path": path, "chunk_index": idx})
    return out


def _filter_targets_by_disk(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop ``update`` targets whose path is missing on disk (cannot update)."""
    kept: list[dict[str, Any]] = []
    for t in targets:
        path = t["path"]
        action = t["action"]
        exists = (config.WORK_DIR / path).exists()
        if action == "update" and not exists:
            log.warning("  plan: dropped target (update but path missing): %s", path)
            continue
        kept.append(t)
    return kept


def plan_task(task: dict, repo_map: str) -> dict[str, Any]:
    """
    Produce a structured plan: intent, summary, per-path targets, and optional context_chunks.

    Uses ``[llm.roles.planner]`` / ``PLAN_MODEL`` / ``MODEL`` (see ``resolve_effective_llm``).
    Returns an empty plan if planning is disabled or the LLM response can't be parsed.
    """
    if not config.PLAN_ENABLED:
        return _empty_plan()

    expl = (config.PLAN_MODEL or "").strip() or None
    _prov, model = resolve_effective_llm("planner", expl)
    log.info("Planning task: %s (llm: %s / %s)", task["title"], _prov, model)

    user_msg = f"Task: {task['title']}\n\n{task['description']}"
    if repo_map:
        user_msg += f"\n\n{repo_map}"

    if config.AGENT_TOOLS_ENABLED:
        from .agent_loop import run_agent_loop
        from .tools import PLAN_TOOLS, build_tools_prompt
        system = PLAN_SYSTEM + "\n\n" + build_tools_prompt(PLAN_TOOLS) + _TOOLS_SUFFIX
    else:
        system = PLAN_SYSTEM

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_msg},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info(
        "  plan context: total≈%dtok | agent_tools=%s",
        total_chars // 4,
        config.AGENT_TOOLS_ENABLED,
    )

    if config.AGENT_TOOLS_ENABLED:
        result = run_agent_loop(
            messages, work_dir=config.WORK_DIR, model=model, tag="plan", role="planner"
        )
    else:
        result = ollama_chat_json(
            messages, temperature=0.1, tag="plan", model=model, role="planner"
        )

    return _parse_plan(result)


def _parse_plan(result: object) -> dict[str, Any]:
    """Validate and normalise the raw LLM output into the planner plan dict."""
    if not isinstance(result, dict):
        log.warning("Plan response was not a dict — using empty plan")
        return _empty_plan()

    intent = str(result.get("intent") or "").strip() or "modify_code"
    summary = str(result.get("summary") or "").strip()
    targets = _filter_targets_by_disk(_parse_plan_targets(result.get("targets")))
    context_chunks = _parse_plan_context_chunks(result.get("context_chunks"))

    plan: dict[str, Any] = {
        "intent": intent,
        "summary": summary,
        "targets": targets,
        "context_chunks": context_chunks,
    }

    preview = summary[:80] if summary else (
        targets[0]["path"] if targets else "(no targets)"
    )
    if len(preview) > 80:
        preview = preview[:77] + "…"
    log.info(
        "  plan result: intent=%s targets=%d context_chunks=%d — %s",
        intent,
        len(targets),
        len(context_chunks),
        preview,
    )
    return plan


def is_answer_question_intent(intent: object) -> bool:
    """True when the planner classified the task as Q&A (no repo edits)."""
    s = str(intent or "").strip().lower().replace("-", "_")
    return s in {INTENT_ANSWER_QUESTION, "qa", "question_only", "ask_only", "informational"}


def _as_str_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v]
    return []
