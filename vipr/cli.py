from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from orchestrator.run_config import OrchestratorCliConfig


def _add_orchestrator_shared_arguments(parser: argparse.ArgumentParser) -> None:
    """Flags shared by main ``vipr`` and ``vipr ask``."""
    from orchestrator.config import (
        AGENT_MAX_ROUNDS,
        DEFAULT_MAX_CYCLES,
        DEFAULT_MODEL,
        DEFAULT_THRESHOLD,
    )

    parser.add_argument("--work-dir", default=".", help="Working directory")
    parser.add_argument("--tasks", type=Path, default=None, help="Path to tasks JSON file")
    parser.add_argument("--base-branch", default="main", help="Git base branch (default: main)")
    parser.add_argument(
        "--pr-base",
        default=None,
        help="Branch that PRs target (default: same as --base-branch)",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=(
            "LLM model id, or ``provider:model`` (e.g. ``google:gemini-2.0-flash``) to set backend "
            "and model together. Ignored as a provider hint when ``--llm-provider`` is also set."
        ),
    )
    parser.add_argument(
        "--llm-provider",
        default=None,
        metavar="NAME",
        help=(
            "Backend for all phases unless overridden in [llm.roles]: "
            "ollama | openai | anthropic | google (aliases: gpt, claude, gemini). "
            "Default: from [llm] / LLM_PROVIDER env / ollama."
        ),
    )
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
    parser.add_argument(
        "--max-usd",
        type=float,
        default=None,
        metavar="FLOAT",
        help="Stop making LLM calls once run cost reaches this many USD (default: no cap)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="NDJSON on stdout: one usage line per LLM call, one result line per task",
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
    parser.add_argument(
        "--no-review-plan",
        action="store_true",
        help="Skip the review planning pass (overrides [review] plan_enabled)",
    )
    parser.add_argument("--no-gh", action="store_true", help="Skip gh calls")
    parser.add_argument("--no-git", action="store_true", help="Skip git operations")
    parser.add_argument(
        "--plan-model",
        default=None,
        help=(
            "Planning model id only, or ``provider:model`` for a planner-specific backend "
            "(default: same as --model)"
        ),
    )
    parser.add_argument(
        "--no-agent-tools",
        action="store_false",
        dest="agent_tools",
        default=True,
        help=(
            "Disable ReAct file-read/search tool loop (single-shot model calls per phase). "
            "On by default; always on for `vipr ask`."
        ),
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


def build_orchestrator_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Vipr",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Task sources (in priority order):
  WORDS …          inline tasks (same as --task; quote for a single multi-word task)
  --task WORD …    inline tasks (each WORD is a separate task unless grouped in quotes)
  --tasks FILE     load from a JSON file
  (none)           fetch open issues from GitHub via gh CLI

Git/gh aliases:
  --git-cmd git.dnl_key   use a non-standard git binary
  --gh-cmd  gh.dnl        use a non-standard gh binary

Per-project config (.vipr.toml in work-dir or tasks-file dir):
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

Debug one agent tool (short output on stdout):
  vipr tool TOOL_NAME --help
  vipr tool run_linter          # uses [cycle].tools or auto-detected lint from the repo
  vipr tool run_tests           # same for tests

Q&A (answer printed to stdout):
  vipr ask how does logging work in this repo
  vipr ask --tasks questions.json
        """,
    )
    _add_orchestrator_shared_arguments(parser)
    parser.add_argument("--task", help="Task to work on next", nargs="+")
    parser.add_argument(
        "task_words",
        nargs="*",
        metavar="WORD",
        help="Inline task(s), same as --task (omit if using --task, --tasks, or GitHub issues)",
    )
    return parser


def build_ask_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vipr ask",
        description=(
            "Answer questions about the repository using read/search tools; "
            "prints the model answer to stdout."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Task source (same as main vipr):
  WORDS …          one inline question
  --tasks FILE     one answer per task in the JSON file
  (neither)        fetch GitHub issues (unless --no-gh)

Examples:
  vipr ask what CLI flags exist
  vipr ask --model llama3.2 --work-dir ~/proj how is logging configured
  vipr ask --tasks my-questions.json --only id1 id2
        """,
    )
    _add_orchestrator_shared_arguments(parser)
    parser.add_argument(
        "ask",
        nargs="*",
        metavar="WORD",
        help="Question words (omit if using --tasks or GitHub issues)",
    )
    return parser


def _tool_cli_kv_pairs(pairs: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in pairs:
        if "=" not in item:
            raise SystemExit(f"Invalid --arg (expected KEY=VALUE): {item!r}")
        k, _, v = item.partition("=")
        k, v = k.strip(), v.strip()
        if not k:
            raise SystemExit(f"Invalid --arg: {item!r}")
        out[k] = v
    return out


def _apply_orchestrator_config_for_tool_cli(
    work_dir: Path, allow_run_command: bool, *, no_detect: bool = False
) -> None:
    """Minimal orchestrator.config setup so run_tests / run_linter / run_command behave."""
    from orchestrator import config as oc
    from orchestrator.autodetect import detect_project
    from orchestrator.config import load_config_file

    oc.WORK_DIR = work_dir.resolve()
    cfg = load_config_file([oc.WORK_DIR])
    cmds = cfg.get("commands", {})
    tool_cfg = cfg.get("tools", {})
    oc.GIT_CMD = cmds.get("git", tool_cfg.get("git_cmd", "git"))
    oc.GH_CMD = cmds.get("gh", tool_cfg.get("gh_cmd", "gh"))
    oc.CYCLE_TOOLS = list(cfg.get("cycle", {}).get("tools", []))
    agent_cfg = cfg.get("agent", {})
    oc.AGENT_ALLOW_RUN_COMMAND = allow_run_command or agent_cfg.get("allow_run_command", False)

    if not no_detect:
        try:
            oc.PROJECT_PROFILE = detect_project(oc.WORK_DIR)
            detected = oc.PROJECT_PROFILE.as_cycle_tools()
            if detected:
                explicit_names = {t["name"] for t in oc.CYCLE_TOOLS}
                extra = [t for t in detected if t["name"] not in explicit_names]
                if extra:
                    oc.CYCLE_TOOLS = oc.CYCLE_TOOLS + extra
        except Exception:
            oc.PROJECT_PROFILE = None


def main_tool(argv: list[str]) -> None:
    """Run a single agent tool and print its return string (for debugging)."""
    from orchestrator.tools import execute_tool
    from orchestrator.tools.registry import TOOL_REGISTRY

    parser = argparse.ArgumentParser(
        prog="vipr tool",
        description=(
            "Run one orchestrator agent tool and print its string result. "
            "Reads .vipr.toml in --work-dir for cycle tools and allow_run_command. "
            "When [cycle].tools is empty, project stack auto-detection fills test/lint commands "
            "(same as full orchestrator) unless --no-detect."
        ),
    )
    parser.add_argument(
        "tool_name",
        choices=sorted(TOOL_REGISTRY.keys()),
        help="Registered tool name",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Project root (default: current working directory)",
    )
    parser.add_argument(
        "--branch",
        default="",
        help="Branch placeholder for run_tests / run_linter",
    )
    parser.add_argument("--task-id", default="", help="Task id placeholder for cycle tools")
    parser.add_argument(
        "-a",
        "--arg",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Tool argument (repeatable); merged after --args-json",
    )
    parser.add_argument(
        "--args-json",
        default=None,
        help='JSON object for tool args (merged first), e.g. \'{"path":"src/x.py"}\'',
    )
    parser.add_argument(
        "--allow-run-command",
        action="store_true",
        help="Enable run_command shell (overrides .vipr.toml for this invocation)",
    )
    parser.add_argument(
        "--no-detect",
        action="store_true",
        help="Do not merge auto-detected test/lint cycle tools (only [cycle].tools from TOML)",
    )
    ns = parser.parse_args(argv)
    work_dir = (ns.work_dir or Path.cwd()).resolve()
    _apply_orchestrator_config_for_tool_cli(
        work_dir, ns.allow_run_command, no_detect=ns.no_detect
    )

    tool_args: dict = {}
    if ns.args_json:
        tool_args.update(json.loads(ns.args_json))
    tool_args.update(_tool_cli_kv_pairs(ns.arg))

    out = execute_tool(ns.tool_name, tool_args, work_dir, ns.branch, ns.task_id)
    print(out.rstrip("\n"))


def _orchestrator_config_from_namespace(
    ns: argparse.Namespace,
    *,
    ask: bool,
    inline_tasks: tuple[str, ...] | None,
    agent_tools: bool | None = None,
) -> OrchestratorCliConfig:
    def tup(x: list[str] | None) -> tuple[str, ...] | None:
        return tuple(x) if x else None

    effective_agent_tools = ns.agent_tools if agent_tools is None else agent_tools
    work_dir = Path(ns.work_dir).resolve()
    review_plan = False
    if not ns.no_review_plan:
        from orchestrator.config import load_config_file

        search = [work_dir]
        if ns.tasks:
            search.insert(0, Path(ns.tasks).parent.resolve())
        review_plan = bool(load_config_file(search).get("review", {}).get("plan_enabled", True))
    return OrchestratorCliConfig(
        review_plan=review_plan,
        work_dir=work_dir,
        tasks=ns.tasks,
        base_branch=ns.base_branch,
        pr_base=ns.pr_base,
        model=ns.model,
        llm_provider=ns.llm_provider,
        threshold=ns.threshold,
        max_cycles=ns.max_cycles,
        max_usd=ns.max_usd,
        json_output=ns.json,
        only=tup(ns.only),
        no_check=ns.no_check,
        no_tools=ns.no_tools,
        no_resume=ns.no_resume,
        no_detect=ns.no_detect,
        no_plan=ns.no_plan,
        no_gh=ns.no_gh,
        no_git=ns.no_git,
        plan_model=ns.plan_model,
        agent_tools=effective_agent_tools,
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
        inline_tasks=inline_tasks,
        ask=ask,
    )


def parse_orchestrator_args(argv: list[str] | None = None) -> OrchestratorCliConfig:
    ns = build_orchestrator_arg_parser().parse_args(argv)

    def tup_task(x: list[str] | None) -> tuple[str, ...] | None:
        return tuple(x) if x else None

    if ns.task and ns.task_words:
        print(
            "vipr: use either positional WORDS or --task, not both.",
            file=sys.stderr,
        )
        sys.exit(2)

    inline = tup_task(ns.task_words) if ns.task_words else tup_task(ns.task)

    return _orchestrator_config_from_namespace(
        ns,
        ask=False,
        inline_tasks=inline,
        agent_tools=None,
    )


def parse_ask_args(argv: list[str] | None = None) -> OrchestratorCliConfig:
    ns = build_ask_arg_parser().parse_args(argv)
    has_question = bool(ns.ask)
    has_tasks = ns.tasks is not None
    if not has_question and not has_tasks and ns.no_gh:
        print(
            "vipr ask: give question WORDS, or --tasks FILE, or omit --no-gh for GitHub issues.",
            file=sys.stderr,
        )
        sys.exit(2)

    def tup_q(words: list[str]) -> tuple[str, ...] | None:
        return tuple(words) if words else None

    return _orchestrator_config_from_namespace(
        ns,
        ask=True,
        inline_tasks=tup_q(ns.ask),
        agent_tools=True,
    )


def main(argv: list[str] | None = None) -> None:
    """Console script entry: orchestrator run, or ``vipr tool …`` for debugging."""
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if argv_list and argv_list[0] == "tool":
        main_tool(argv_list[1:])
        return

    if argv_list and argv_list[0] == "pilot":
        from vipr.pilot.cli import main as pilot_main

        sys.exit(pilot_main(argv_list[1:]))

    if argv_list and argv_list[0] == "ask":
        from orchestrator import usage
        from orchestrator.__main__ import run_orchestrator

        cfg = parse_ask_args(argv_list[1:])
        usage.set_cap(cfg.max_usd)
        run_orchestrator(cfg)
        return

    from orchestrator import usage
    from orchestrator.__main__ import run_orchestrator

    cfg = parse_orchestrator_args(argv_list)
    usage.set_cap(cfg.max_usd)
    run_orchestrator(cfg)


if __name__ == "__main__":
    main()
