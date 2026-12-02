from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OrchestratorCliConfig:
    """CLI + startup flags for the orchestrator (parsed argv → structured config)."""

    work_dir: Path
    tasks: Path | None
    base_branch: str
    pr_base: str | None
    model: str
    # ollama | openai | anthropic | google (aliases: gpt, claude, gemini);
    # None = use TOML / env only
    llm_provider: str | None
    threshold: float
    max_cycles: int
    only: tuple[str, ...] | None
    no_check: bool
    no_tools: bool
    no_resume: bool
    no_detect: bool
    no_plan: bool
    no_gh: bool
    no_git: bool
    plan_model: str | None
    agent_tools: bool
    agent_max_rounds: int | None
    allow_run_command: bool
    no_index: bool
    embed_model: str | None
    git_cmd: str | None
    gh_cmd: str | None
    github_owner: str | None
    github_repo: str | None
    issue_labels: tuple[str, ...] | None
    issue_state: str | None
    inline_tasks: tuple[str, ...] | None
    # Q&A mode: agent tools + final JSON {answer, sources}; prints answer to stdout
    ask: bool = False
    # Plan reviews before implementation; off via --no-review-plan or [review] plan_enabled=false
    review_plan: bool = True
    # Per-run USD cap (None = unlimited); LLM calls past it raise BudgetExceeded
    max_usd: float | None = None
    # NDJSON on stdout (usage + result lines); stdout carries nothing else
    json_output: bool = False
