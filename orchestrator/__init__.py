"""
VIPR orchestrator package.

Public API re-exported from submodules for backward compatibility.
"""

import json as _json
import re as _re
import subprocess as _subprocess

from .__main__ import main
from .agent_loop import run_agent_loop
from .autodetect import ProjectProfile, StackProfile, detect_project
from .config import (
    DEFAULT_MAX_CYCLES,
    DEFAULT_MODEL,
    DEFAULT_THRESHOLD,
    PERSPECTIVES,
    REVIEW_SYSTEM,
    WORK_DIR,
    load_config_file,
)
from .editor import apply_edits, retry_edits_with_llm, split_large_edits
from .executor import _run, run_tools
from .github import (
    format_cycle_summary_comment,
    format_review_comment,
    gh_fetch_pr_comments,
    gh_run,
)
from .llm import (
    _log_thinking,
    _parse_plain_review,
    check_llm,
    classify_diff,
    doc_retrieve,
    extract_json,
    ollama_chat,
)
from .planner import INTENT_ANSWER_QUESTION, PLAN_SYSTEM, is_answer_question_intent, plan_task
from .repo_map import build_repo_map
from .reviewer import run_all_reviews, run_review
from .screenshots import run_playwright_screenshots
from .storage import save_cycle
from .tools import (
    IMPLEMENT_TOOLS,
    PLAN_TOOLS,
    REVIEW_TOOLS,
    TOOL_REGISTRY,
    build_tools_prompt,
    execute_tool,
)


def load_prerequisites_config() -> dict:
    """Load the project config for prerequisite PR checking."""
    return load_config_file([WORK_DIR])


def check_prerequisites(task: dict) -> list[int]:
    """Return IDs of prerequisite PRs that have not yet been merged."""
    cfg = load_prerequisites_config()
    if not cfg.get("prerequisites", {}).get("check_before_review", False):
        return []

    pr_numbers: list[int] = list(task.get("prerequisite_prs", []))

    text = task.get("title", "") + " " + task.get("description", "")
    for match in _re.finditer(r"(?:PR)?#(\d+)", text):
        num = int(match.group(1))
        if num not in pr_numbers:
            pr_numbers.append(num)

    unmerged = []
    for pr_num in pr_numbers:
        result = _subprocess.run(
            ["gh", "pr", "view", str(pr_num), "--json", "state"],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            data = _json.loads(result.stdout)
            if data.get("state") != "MERGED":
                unmerged.append(pr_num)
    return unmerged


def format_prerequisite_comment(unmerged_prs: list[int], cycle: int) -> str:
    if not unmerged_prs:
        return ""
    pr_refs = ", ".join(f"#{n}" for n in unmerged_prs)
    return (
        f"### Prerequisite PRs Not Yet Merged (Cycle {cycle})\n\n"
        f"The following prerequisite PRs must be merged before this review can continue:\n\n"
        f"{pr_refs}"
    )


__all__ = [  # noqa: RUF022  — grouped by area, not strict alphabetical order
    # config
    "DEFAULT_MAX_CYCLES",
    "DEFAULT_MODEL",
    "DEFAULT_THRESHOLD",
    "PERSPECTIVES",
    "REVIEW_SYSTEM",
    "load_config_file",
    # autodetect
    "detect_project",
    "ProjectProfile",
    "StackProfile",
    # editor
    "apply_edits",
    "retry_edits_with_llm",
    "split_large_edits",
    # executor
    "_run",
    "run_tools",
    # repo_map
    "build_repo_map",
    # planner
    "INTENT_ANSWER_QUESTION",
    "PLAN_SYSTEM",
    "is_answer_question_intent",
    "plan_task",
    # tools
    "TOOL_REGISTRY",
    "PLAN_TOOLS",
    "IMPLEMENT_TOOLS",
    "REVIEW_TOOLS",
    "execute_tool",
    "build_tools_prompt",
    # agent_loop
    "run_agent_loop",
    # github
    "format_cycle_summary_comment",
    "format_review_comment",
    "gh_fetch_pr_comments",
    "gh_run",
    # llm
    "_log_thinking",
    "_parse_plain_review",
    "check_llm",
    "classify_diff",
    "doc_retrieve",
    "extract_json",
    "ollama_chat",
    # reviewer
    "run_all_reviews",
    "run_review",
    # screenshots
    "run_playwright_screenshots",
    # storage
    "save_cycle",
    # runner
    "main",
    # prerequisites
    "load_prerequisites_config",
    "check_prerequisites",
    "format_prerequisite_comment",
]
