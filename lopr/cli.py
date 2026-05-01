from __future__ import annotations

import argparse
from pathlib import Path

from lopr.config import Config, OrchestratorCliConfig
from lopr.executor import run_tasks


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="lopr: LLM-powered PR reviewer")
    parser.add_argument("--base-branch", default="main", help="Target branch for PRs")
    parser.add_argument(
        "--isolated",
        action="store_true",
        default=False,
        help=(
            "Run in isolated mode: each task PR targets the base branch "
            "directly with no session branch and no auto-merge. "
            "(Default: session branch mode)"
        ),
    )
    parser.add_argument("--threshold", type=float, default=0.8, help="Review score threshold")
    return parser.parse_args(argv)


def main_legacy(argv=None):
    """Placeholder task runner (separate from the orchestrator CLI)."""
    args = parse_args(argv)
    config = Config(
        base_branch=args.base_branch,
        isolated=args.isolated,
        review_threshold=args.threshold,
    )
    tasks = []
    run_tasks(config, tasks)


def build_orchestrator_arg_parser() -> argparse.ArgumentParser:
    from orchestrator.config import (
        AGENT_MAX_ROUNDS,
        DEFAULT_MAX_CYCLES,
        DEFAULT_MODEL,
        DEFAULT_THRESHOLD,
    )

    parser = argparse.ArgumentParser(
        description="Lopr Orchestrator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Task sources (in priority order):
  --tasks FILE     load from a JSON file
  (none)           fetch open issues from GitHub via gh CLI

Git/gh aliases:
  --git-cmd git.dnl_key   use a non-standard git binary
  --gh-cmd  gh.dnl        use a non-standard gh binary

Per-project config (.orchestrator.toml in work-dir or tasks-file dir):
  [commands]
  git = "git.dnl_key"
  gh  = "gh.dnl"
  [github]
  owner         = "myorg"
  repo          = "myrepo"
  issue_labels  = ["ai-task"]
  issue_state   = "open"

Scoring: each reviewer gives 0-10 (0=no issues, 10=critical).
PR approved when mean per-reviewer score <= --threshold (default 3.0).
        """,
    )
    parser.add_argument("--work-dir", default=".", help="Working directory")
    parser.add_argument("--tasks", type=Path, default=None, help="Path to tasks JSON file")
    parser.add_argument("--base-branch", default="main", help="Git base branch (default: main)")
    parser.add_argument(
        "--pr-base",
        default=None,
        help="Branch that PRs target (default: same as --base-branch)",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name")
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=(
            "Mean per-reviewer score threshold for auto-approval "
            f"(default {DEFAULT_THRESHOLD}; lower=stricter; max 10.0)"
        ),
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=DEFAULT_MAX_CYCLES,
        help=f"Max review+fix cycles per task (default {DEFAULT_MAX_CYCLES})",
    )
    parser.add_argument("--only", nargs="+", metavar="ID", help="Run only these task IDs")
    parser.add_argument("--no-check", action="store_true", help="Skip Ollama connectivity check")
    parser.add_argument("--no-tools", action="store_true", help="Skip cycle tool execution")
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Skip checking for open PRs from previous runs",
    )
    parser.add_argument(
        "--no-detect",
        action="store_true",
        help="Skip project stack auto-detection",
    )
    parser.add_argument(
        "--no-plan",
        action="store_true",
        help="Skip planning pass before implementation",
    )
    parser.add_argument("--no-gh", action="store_true", help="Skip gh calls")
    parser.add_argument("--no-git", action="store_true", help="Skip git operations")
    parser.add_argument(
        "--plan-model",
        default=None,
        help="Ollama model for planning (default: same as --model)",
    )
    parser.add_argument(
        "--agent-tools",
        action="store_true",
        help="Enable ReAct tool-use loop for all phases",
    )
    parser.add_argument(
        "--agent-max-rounds",
        type=int,
        default=None,
        help=f"Max tool-use rounds per phase (default {AGENT_MAX_ROUNDS})",
    )
    parser.add_argument(
        "--allow-run-command",
        action="store_true",
        help="Allow LLM to run arbitrary shell commands via run_command tool",
    )
    parser.add_argument(
        "--no-index",
        action="store_true",
        help="Skip building the semantic project index (use BM25 + full doc context)",
    )
    parser.add_argument(
        "--embed-model",
        default=None,
        help=f"Ollama embedding model (default: {DEFAULT_MODEL})",
    )
    parser.add_argument("--git-cmd", default=None, help="git binary/alias (e.g. git.dnl_key)")
    parser.add_argument("--gh-cmd", default=None, help="gh binary/alias (e.g. gh.dnl)")
    parser.add_argument(
        "--github-owner",
        default=None,
        help="GitHub repo owner (auto-detected from remote if omitted)",
    )
    parser.add_argument(
        "--github-repo",
        default=None,
        help="GitHub repo name (auto-detected from remote if omitted)",
    )
    parser.add_argument(
        "--issue-labels",
        nargs="+",
        metavar="LABEL",
        default=None,
        help="Filter GitHub issues by label(s)",
    )
    parser.add_argument(
        "--issue-state",
        default=None,
        choices=["open", "closed", "all"],
        help="GitHub issue state to fetch (default: open)",
    )
    parser.add_argument("--task", help="Task to work on next", nargs="+")
    return parser


def parse_orchestrator_args(argv: list[str] | None = None) -> OrchestratorCliConfig:
    ns = build_orchestrator_arg_parser().parse_args(argv)

    def tup(x: list[str] | None) -> tuple[str, ...] | None:
        return tuple(x) if x else None

    return OrchestratorCliConfig(
        work_dir=Path(ns.work_dir).resolve(),
        tasks=ns.tasks,
        base_branch=ns.base_branch,
        pr_base=ns.pr_base,
        model=ns.model,
        threshold=ns.threshold,
        max_cycles=ns.max_cycles,
        only=tup(ns.only),
        no_check=ns.no_check,
        no_tools=ns.no_tools,
        no_resume=ns.no_resume,
        no_detect=ns.no_detect,
        no_plan=ns.no_plan,
        no_gh=ns.no_gh,
        no_git=ns.no_git,
        plan_model=ns.plan_model,
        agent_tools=ns.agent_tools,
        agent_max_rounds=ns.agent_max_rounds,
        allow_run_command=ns.allow_run_command,
        no_index=ns.no_index,
        embed_model=ns.embed_model,
        git_cmd=ns.git_cmd,
        gh_cmd=ns.gh_cmd,
        github_owner=ns.github_owner,
        github_repo=ns.github_repo,
        issue_labels=tup(ns.issue_labels),
        issue_state=ns.issue_state,
        inline_tasks=tup(ns.task),
    )


def main(argv: list[str] | None = None) -> None:
    """Console script entry: parse CLI and run the orchestrator."""
    from orchestrator.__main__ import run_orchestrator

    run_orchestrator(parse_orchestrator_args(argv))


if __name__ == "__main__":
    main()
