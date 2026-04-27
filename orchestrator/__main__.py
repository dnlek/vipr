import argparse
import logging
import sys
from pathlib import Path

from . import config
from .config import DEFAULT_MAX_CYCLES, DEFAULT_MODEL, DEFAULT_THRESHOLD, load_config_file
from .github import detect_github_owner_repo, format_review_comment
from .reviewer import run_all_reviews

log = logging.getLogger(__name__)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Lopr Orchestrator")
    parser.add_argument("--work-dir", default=".", help="Working directory")
    parser.add_argument("--tasks", type=Path, default=None, help="Path to tasks file")
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"Mean per-reviewer score threshold for auto-approval (default {DEFAULT_THRESHOLD}; lower=stricter; max 10.0)",
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=DEFAULT_MAX_CYCLES,
        help=f"Max review+fix cycles per task (default {DEFAULT_MAX_CYCLES})",
    )
    parser.add_argument("--only", nargs="+", metavar="ID", help="Run only these task IDs")
    parser.add_argument("--no-check", action="store_true", help="Skip Ollama connectivity check")
    parser.add_argument(
        "--no-index",
        action="store_true",
        help="Skip building the semantic project index (use BM25 + full doc context)",
    )
    parser.add_argument(
        "--embed-model", default=None, help=f"Ollama embedding model (default: {DEFAULT_MODEL})"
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
        "--issue-labels", nargs="+", metavar="LABEL", default=None,
        help="Filter GitHub issues by label(s)",
    )
    parser.add_argument(
        "--issue-state",
        default=None,
        choices=["open", "closed", "all"],
        help="GitHub issue state to fetch (default: open)",
    )
    return parser


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = build_arg_parser()
    args = parser.parse_args()

    config.WORK_DIR = Path(args.work_dir).resolve()
    config.REVIEWS_DIR = config.WORK_DIR / "reviews"

    cfg_search = [config.WORK_DIR]
    if args.tasks:
        cfg_search.insert(0, Path(args.tasks).parent.resolve())
    cfg = load_config_file(cfg_search)

    tool_cfg = cfg.get("tools", {})
    config.GH_CMD = args.gh_cmd or tool_cfg.get("gh_cmd", "gh")
    config.GIT_CMD = args.git_cmd or tool_cfg.get("git_cmd", "git")

    gh_cfg = cfg.get("github", {})
    config.GITHUB_OWNER = args.github_owner or gh_cfg.get("owner", "")
    config.GITHUB_REPO = args.github_repo or gh_cfg.get("repo", "")

    if not config.GITHUB_OWNER or not config.GITHUB_REPO:
        log.info("GitHub owner/repo not configured, auto-detecting from remote...")
        config.GITHUB_OWNER, config.GITHUB_REPO = detect_github_owner_repo(str(config.WORK_DIR))
        if not config.GITHUB_OWNER or not config.GITHUB_REPO:
            log.error("Could not detect GitHub owner/repo. Set in .orchestrator.toml or via --github-owner/--github-repo.")
            sys.exit(1)

    log.info("Starting Lopr Orchestrator...")
    log.info("Owner: %s, Repo: %s", config.GITHUB_OWNER, config.GITHUB_REPO)

    # Demo execution
    task = {"id": "demo", "title": "Demo Task", "description": "Demo description"}
    diff = "diff --git a/test.py b/test.py\n+print('hello')"

    reviews = run_all_reviews(diff, task, cycle=1, cfg=cfg)
    for r in reviews:
        print(format_review_comment(r, cycle=1))


if __name__ == "__main__":
    main()
