import logging

from . import config
from .llm import ollama_chat_json

log = logging.getLogger(__name__)

_TOOLS_SUFFIX = "\n\nUse tools to inspect relevant files before producing the plan JSON."

PLAN_SYSTEM = """\
You are a software planner. Identify what to change and emit a short ordered checklist the
implementer can follow. Do NOT write code. No paragraphs in JSON string values.

Return ONLY a valid JSON object:
{
  "steps": ["imperative line 1", "imperative line 2"],
  "files_to_touch": ["path/to/existing/file.py"],
  "new_files": ["path/to/new/file.py"],
  "approach": "",
  "notes": ""
}

Rules:
- "steps": REQUIRED — ordered checklist (about 3-15 strings). One discrete action per string,
  imperative mood, each line under 120 characters. Good examples: `Search repo for "oldname"`,
  `Replace string "oldname" with "newname" in code and config`,
  `Rename package directory oldname/ to newname/`, `Run linter`, `Run tests`,
  `Verify no "oldname" remains`. Bad: long prose, multi-sentence blobs, or repeating the task
  description.
- "files_to_touch": existing files that need modification — exact paths from the repo map only
  (do not invent paths). Keep small unless the task truly needs the whole repo.
- Prefer **get_chunks** on those paths (optional chunk_type=ast for functions/classes) before
  **get_code** — it returns indexed snippets + structure so you avoid inventing file contents.
- "new_files": new paths to create; use [] if none.
- "approach": optional headline only (at most ~15 words), or "" — never use this field for a
  paragraph; put detail in "steps" instead.
- "notes": one sentence of constraints or "".
"""

_EMPTY_PLAN: dict = {
    "steps": [],
    "files_to_touch": [],
    "new_files": [],
    "approach": "",
    "notes": "",
}


def plan_task(task: dict, repo_map: str) -> dict:
    """
    Produce a lightweight plan: which files to touch and how to approach the task.

    Uses config.PLAN_MODEL when set, falls back to config.MODEL. Returns _EMPTY_PLAN
    if planning is disabled or the LLM response can't be parsed.
    """
    if not config.PLAN_ENABLED:
        return _EMPTY_PLAN.copy()

    model = config.PLAN_MODEL or config.MODEL
    log.info("Planning task: %s (model: %s)", task["title"], model)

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
        result = run_agent_loop(messages, work_dir=config.WORK_DIR, model=model, tag="plan")
    else:
        result = ollama_chat_json(messages, temperature=0.1, tag="plan", model=model)

    return _parse_plan(result)


def _parse_plan(result: object) -> dict:
    """Validate and normalise the raw LLM output into a plan dict."""
    if not isinstance(result, dict):
        log.warning("Plan response was not a dict — using empty plan")
        return _EMPTY_PLAN.copy()

    plan: dict = {
        "steps": _as_str_list(result.get("steps")),
        "files_to_touch": _as_str_list(result.get("files_to_touch")),
        "new_files": _as_str_list(result.get("new_files")),
        "approach": str(result.get("approach") or ""),
        "notes": str(result.get("notes") or ""),
    }

    # Filter out files that don't exist so implement() doesn't try to read them
    existing = [fp for fp in plan["files_to_touch"] if (config.WORK_DIR / fp).exists()]
    dropped = set(plan["files_to_touch"]) - set(existing)
    if dropped:
        log.warning("  plan: dropped %d non-existent path(s): %s", len(dropped), sorted(dropped))
    plan["files_to_touch"] = existing

    step_preview = plan["steps"][0] if plan["steps"] else (plan["approach"] or "(no steps)")
    if len(step_preview) > 80:
        step_preview = step_preview[:77] + "…"
    log.info(
        "  plan result: steps=%d touch=%d new=%d — %s",
        len(plan["steps"]),
        len(plan["files_to_touch"]),
        len(plan["new_files"]),
        step_preview,
    )
    return plan


def _as_str_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v]
    return []
