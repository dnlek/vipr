import contextlib
import json
import logging
import os
import signal
import sys
from pathlib import Path

from vipr.config import OrchestratorCliConfig

from . import config
from . import progress as _prog
from .autodetect import detect_project
from .config import load_config_file
from .engine import Engine
from .executor import (
    _run,
    ensure_git_repo,
)
from .fixes import (
    _prioritize_paths_for_tool_fix,  # noqa: F401  re-exported for tests
)
from .github import (
    detect_github_owner_repo,
    github_configured,
)
from .implement import ASK_SYSTEM, IMPL_SYSTEM, _implement_via_planner_ask, implement  # noqa: F401
from .llm import check_llm, load_project_docs
from .pipeline import _maybe_browser_repro, run_ask_qa, run_task, save_task_summary  # noqa: F401
from .pr_resume import _resume_pr_fix_cycle, resume_open_prs  # noqa: F401
from .progress import StatusAwareHandler
from .sources import (
    GitHubIssuesSource,
    InlineSource,
    JsonFileSource,
    TaskSource,
    TaskSourceError,
    filter_only,
)
from .state import FileRunStateStore
from .vipr_state import sync_vipr_file_index

log = logging.getLogger(__name__)


def _sigint_handler(signum: int, frame: object) -> None:
    config._shutdown = True
    with _prog._term_lock:  # RLock — safe even if signal fires while main thread holds it
        s = _prog._active
        if s is not None and s._use_tty:
            s._done = True       # prevent tick() and __exit__ from re-drawing/erasing
            _prog._active = None
            s._erase_nolock()    # clear spinner line; also resets s._width → 0
        sys.stderr.write("  Aborting — waiting for current LLM call to finish...\n")
        sys.stderr.flush()
    raise KeyboardInterrupt


def run_preflight_checks(need_gh: bool) -> None:
    errors: list[str] = []
    warnings: list[str] = []

    r = _run(config.GIT_CMD, ["--version"], check=False)
    if r.returncode != 0:
        errors.append(
            f"git command not found: '{config.GIT_CMD}'. "
            "Set --git-cmd or [commands] git in .vipr.toml"
        )
    else:
        log.info("git OK: %s", r.stdout.strip())

    if need_gh:
        r = _run(config.GH_CMD, ["--version"], check=False)
        if r.returncode != 0:
            errors.append(
                f"gh command not found: '{config.GH_CMD}'. "
                "Install from cli.github.com or set --gh-cmd / [commands] gh in .vipr.toml"
            )
        else:
            log.info("gh OK: %s", r.stdout.splitlines()[0].strip())

        r = _run(config.GH_CMD, ["auth", "status"], check=False)
        if r.returncode != 0:
            errors.append(
                f"gh is not authenticated (run: {config.GH_CMD} auth login).\n"
                f"  {r.stderr.strip()}"
            )
        else:
            log.info("gh auth: OK")

    if config.GIT_ENABLED:
        r = _run(config.GIT_CMD, ["remote", "get-url", "origin"], cwd=config.WORK_DIR, check=False)
        if r.returncode != 0:
            warnings.append(
                "No 'origin' remote configured. Branches stay local. "
                f"Add one with: {config.GIT_CMD} remote add origin <url>"
            )
        else:
            log.info("origin: %s", r.stdout.strip())

        r = _run(config.GIT_CMD, ["status", "--porcelain"], cwd=config.WORK_DIR, check=False)
        if r.stdout.strip():
            warnings.append("Working tree has uncommitted changes — agent commits may include them")

        for w in warnings:
            log.warning("Pre-flight: %s", w)
        if errors:
            for e in errors:
                log.error("Pre-flight FAILED: %s", e)
            raise RuntimeError(f"{len(errors)} pre-flight check(s) failed — see above")


_json_out = None  # real stdout while ``--json`` is active (NDJSON sink), else None


def _emit_json(obj: dict) -> None:
    out = _json_out or sys.stdout
    out.write(json.dumps(obj, default=str) + "\n")
    out.flush()


def run_orchestrator(cli_cfg: OrchestratorCliConfig) -> None:
    """Run the orchestrator. Under ``--json`` stdout carries only NDJSON lines."""
    if not cli_cfg.json_output:
        _run_orchestrator(cli_cfg)
        return
    global _json_out
    from dataclasses import asdict

    from . import usage

    _json_out = sys.stdout
    usage.set_sink(lambda ev: _emit_json({"type": "usage", **asdict(ev)}))
    try:
        # stray print() calls anywhere in the pipeline go to stderr, not into the stream
        with contextlib.redirect_stdout(sys.stderr):
            _run_orchestrator(cli_cfg)
    finally:
        usage.set_sink(None)
        _json_out = None


def _run_orchestrator(cli_cfg: OrchestratorCliConfig) -> None:
    handler = StatusAwareHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    signal.signal(signal.SIGINT, _sigint_handler)

    config.WORK_DIR = cli_cfg.work_dir
    config.REVIEWS_DIR = config.WORK_DIR / "reviews"

    cfg_search = [config.WORK_DIR]
    if cli_cfg.tasks:
        cfg_search.insert(0, Path(cli_cfg.tasks).parent.resolve())
    cfg = load_config_file(cfg_search)
    config.REVIEW_TOML = {"reviewers": cfg.get("reviewers", []), "review": cfg.get("review", {})}

    cmds = cfg.get("commands", {})
    tool_cfg = cfg.get("tools", {})
    gh_cfg = cfg.get("github", {})

    config.GIT_CMD = cli_cfg.git_cmd or cmds.get("git", tool_cfg.get("git_cmd", "git"))
    config.GH_CMD = cli_cfg.gh_cmd or cmds.get("gh", tool_cfg.get("gh_cmd", "gh"))
    config.GITHUB_OWNER = cli_cfg.github_owner or gh_cfg.get("owner", "")
    config.GITHUB_REPO = cli_cfg.github_repo or gh_cfg.get("repo", "")
    config.GITHUB_ISSUE_LABELS = (
        list(cli_cfg.issue_labels)
        if cli_cfg.issue_labels is not None
        else gh_cfg.get("issue_labels", [])
    )
    config.GITHUB_ISSUE_STATE = cli_cfg.issue_state or gh_cfg.get("issue_state", "open")
    config.MODEL = cli_cfg.model
    cli_model_provider: str | None = None
    from .llm_roles import apply_llm_config_section, parse_prefixed_model

    # ``google:gemini-…`` on --model sets default backend unless --llm-provider is also passed
    if not (getattr(cli_cfg, "llm_provider", None) and str(cli_cfg.llm_provider).strip()):
        _prov_main, _name_main = parse_prefixed_model(config.MODEL)
        if _prov_main:
            config.MODEL = _name_main
            cli_model_provider = _prov_main

    config.MAX_CYCLES = cli_cfg.max_cycles
    config.THRESHOLD = cli_cfg.threshold
    pr_base = cli_cfg.pr_base or gh_cfg.get("pr_base") or None
    if not cli_cfg.no_tools:
        config.CYCLE_TOOLS = cfg.get("cycle", {}).get("tools", [])

    # Auto-detect project stack (unless disabled)
    if not cli_cfg.no_detect:
        try:
            config.PROJECT_PROFILE = detect_project(config.WORK_DIR)
            if not cli_cfg.no_tools:
                detected_tools = config.PROJECT_PROFILE.as_cycle_tools()  # type: ignore[union-attr]
                if detected_tools:
                    explicit_names = {t["name"] for t in config.CYCLE_TOOLS}
                    extra = [t for t in detected_tools if t["name"] not in explicit_names]
                    if extra:
                        config.CYCLE_TOOLS = config.CYCLE_TOOLS + extra
                        log.info("Auto-detected %d cycle tool(s) added", len(extra))
        except Exception:
            log.warning("Project auto-detection failed", exc_info=True)

    config.PLAN_ENABLED = not cli_cfg.no_plan
    config.REVIEW_PLAN_ENABLED = cli_cfg.review_plan
    config.GIT_ENABLED = not cli_cfg.no_git
    config.GH_ENABLED = not cli_cfg.no_gh
    config.EMBED_MODEL = cfg.get("models", {}).get("embed", config.EMBED_MODEL)

    apply_llm_config_section(
        cfg.get("llm") or {},
        env_provider=os.environ.get("LLM_PROVIDER", "").strip(),
        models=cfg.get("models") or {},
    )

    # --plan-model wins; else the resolved planner role model ([llm.roles.planner] / [models].plan)
    _role = config.LLM_ROLE_OVERRIDES.get("planner", {})
    config.PLAN_MODEL = ""
    config.PLAN_LLM_PROVIDER = ""
    if cli_cfg.plan_model:
        config.PLAN_MODEL = str(cli_cfg.plan_model).strip()
        _prov_plan, _name_plan = parse_prefixed_model(config.PLAN_MODEL)
        if _prov_plan:
            config.PLAN_MODEL = _name_plan
            config.PLAN_LLM_PROVIDER = _prov_plan
    elif _role.get("model"):
        config.PLAN_MODEL = _role["model"]
        config.PLAN_LLM_PROVIDER = _role.get("provider", "")
    from .providers import resolve_provider_name

    if getattr(cli_cfg, "llm_provider", None) and str(cli_cfg.llm_provider).strip():
        config.LLM_PROVIDER = resolve_provider_name(str(cli_cfg.llm_provider).strip())
    elif cli_model_provider:
        config.LLM_PROVIDER = resolve_provider_name(cli_model_provider)
    agent_cfg = cfg.get("agent", {})
    config.AGENT_TOOLS_ENABLED = cli_cfg.agent_tools
    if "tools_enabled" in agent_cfg:
        config.AGENT_TOOLS_ENABLED = config.AGENT_TOOLS_ENABLED and bool(
            agent_cfg["tools_enabled"]
        )
    if cli_cfg.agent_max_rounds is not None:
        config.AGENT_MAX_ROUNDS = cli_cfg.agent_max_rounds
    elif "max_rounds" in agent_cfg:
        config.AGENT_MAX_ROUNDS = int(agent_cfg["max_rounds"])
    config.AGENT_ALLOW_RUN_COMMAND = (
        cli_cfg.allow_run_command or agent_cfg.get("allow_run_command", False)
    )

    using_github = cli_cfg.tasks is None and not cli_cfg.no_gh

    log.info(
        (
            "Config — llm: %s | model: %s | work-dir: %s | git: %s | gh: %s | "
            "threshold: %.1f/10.0 | max-cycles: %d | base-branch: %s | pr-base: %s"
        ),
        config.LLM_PROVIDER,
        config.MODEL,
        config.WORK_DIR,
        config.GIT_CMD,
        config.GH_CMD,
        config.THRESHOLD,
        config.MAX_CYCLES,
        cli_cfg.base_branch,
        pr_base or cli_cfg.base_branch,
    )

    if not config.GITHUB_OWNER or not config.GITHUB_REPO:
        log.info("GitHub owner/repo not configured, auto-detecting from remote...")
        config.GITHUB_OWNER, config.GITHUB_REPO = detect_github_owner_repo(str(config.WORK_DIR))
        if not config.GITHUB_OWNER or not config.GITHUB_REPO:
            if using_github:
                log.error(
                    "Could not detect GitHub owner/repo. "
                    "Set in .vipr.toml or via --github-owner/--github-repo."
                )
                sys.exit(1)
        else:
            log.info("Auto-detected GitHub repo: %s/%s", config.GITHUB_OWNER, config.GITHUB_REPO)

    log.info("Starting VIPR Orchestrator...")
    log.info("Owner: %s, Repo: %s", config.GITHUB_OWNER, config.GITHUB_REPO)

    need_gh = using_github or github_configured()
    try:
        run_preflight_checks(need_gh=need_gh)
    except RuntimeError:
        sys.exit(1)

    if not cli_cfg.no_check and not check_llm():
        log.error(
            "LLM preflight failed for provider %r — fix credentials or reachability (see logs)",
            config.LLM_PROVIDER,
        )
        sys.exit(1)

    ensure_git_repo()

    try:
        sync_vipr_file_index(config.WORK_DIR)
    except Exception:
        log.warning("Could not refresh .vipr/files.db index", exc_info=True)

    tasks_path: Path | None = None
    if cli_cfg.inline_tasks:
        source: TaskSource = InlineSource(cli_cfg.inline_tasks)
    elif cli_cfg.tasks:
        tasks_path = Path(cli_cfg.tasks)
        source = JsonFileSource(tasks_path)
    else:
        source = GitHubIssuesSource(config.GITHUB_ISSUE_LABELS, config.GITHUB_ISSUE_STATE)
    try:
        tasks = source.load()
    except TaskSourceError as e:
        sys.exit(f"ERROR {e}")

    config.PROJECT_CONTEXT = load_project_docs(
        tasks_path or config.WORK_DIR / "_none_", config.WORK_DIR
    )

    tasks = filter_only(tasks, cli_cfg.only)
    if cli_cfg.only:
        log.info("Running %d filtered task(s): %s", len(tasks), cli_cfg.only)
    else:
        log.info("Running %d task(s)", len(tasks))

    if cli_cfg.ask:
        if not config.AGENT_TOOLS_ENABLED:
            log.error(
                "Ask mode requires agent tools (ReAct loop). Use `vipr ask …` "
                "or ensure agent tools are not disabled (--no-agent-tools / "
                "[agent] tools_enabled)."
            )
            sys.exit(1)
        run_ask_qa(tasks)
        return

    # Check for open PRs from previous runs and let the user decide what to do
    if not cli_cfg.no_resume and resume_open_prs(cli_cfg.base_branch):
        log.info("Exiting at user request.")
        sys.exit(0)

    engine = Engine(run_task=run_task, state=FileRunStateStore(config.REVIEWS_DIR))
    results = engine.run(tasks, cli_cfg.base_branch, pr_base)
    if _json_out is not None:
        for r in results:
            _emit_json({"type": "result", **r})
    else:
        _print_report(results)


def _print_report(results: list[dict]) -> None:
    width = 62
    print(f"\n{'='*width}")
    print("VIPR RUN COMPLETE")
    print(f"{'='*width}")
    for r in results:
        icon = "✓" if r.get("good_to_go") else "✗"
        avgs = " -> ".join(f"{a:.1f}" for a in r.get("avg_scores_per_cycle", []))
        score_part = f" | avg scores: {avgs}" if avgs else ""
        print(f"{icon} [{r['task_id']}] {r['task_title']}")
        print(f"    status={r['status']} | cycles={r.get('cycles_completed', 0)}{score_part}")
    approved = sum(1 for r in results if r.get("good_to_go"))
    print(f"\nApproved: {approved}/{len(results)}")
    print(f"{'='*width}\n")


def main(argv: list[str] | None = None) -> None:
    """Entry point for `python -m orchestrator` (delegates CLI parsing to `vipr.cli`)."""
    from vipr.cli import parse_orchestrator_args

    run_orchestrator(parse_orchestrator_args(argv))


if __name__ == "__main__":
    main()
