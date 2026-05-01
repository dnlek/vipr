import logging
from pathlib import Path

from . import config
from .llm import ollama_chat_json

log = logging.getLogger(__name__)

_TOOLS_SUFFIX = "\n\nUse tools to inspect relevant files before producing the plan JSON."

PLAN_SYSTEM = """\
You are a software architect. Analyze the task and identify the minimal set of files to change.
Do NOT write any code. Be precise and concise.

Return ONLY a valid JSON object:
{
  "files_to_touch": ["path/to/existing/file.py"],
  "new_files": ["path/to/new/file.py"],
  "approach": "one-sentence implementation strategy",
  "notes": "key constraints or dependencies (one sentence, or empty string)"
}

Rules:
- "files_to_touch": existing files that need modification — use exact paths from the repo map
  (same spelling as listed, e.g. lopr/… vs orchestrator/… — do not invent paths).
- "new_files": new files to create — may be empty list
- "approach": one clear sentence describing HOW to implement this
- List only files directly relevant to this task; keep the list small (order-of-ten files),
  not the whole repo, unless the task truly requires touching every file.
"""

_EMPTY_PLAN: dict = {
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
        from .tools import build_tools_prompt, PLAN_TOOLS
        system = PLAN_SYSTEM + "\n\n" + build_tools_prompt(PLAN_TOOLS) + _TOOLS_SUFFIX
    else:
        system = PLAN_SYSTEM

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_msg},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info("  plan context: total≈%dtok | agent_tools=%s", total_chars // 4, config.AGENT_TOOLS_ENABLED)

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

    log.info(
        "  plan result: touch=%d new=%d — %s",
        len(plan["files_to_touch"]), len(plan["new_files"]), plan["approach"] or "(no approach)",
    )
    return plan


def _as_str_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v]
    return []
