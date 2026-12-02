import logging
import os
import sys

from . import config
from .editor import apply_edits, retry_edits_with_llm, split_large_edits
from .executor import _run, commit_all, filter_gitignored, get_diff, write_files
from .fixes import apply_fixes
from .github import (
    find_open_vipr_prs,
    format_cycle_summary_comment,
    format_review_comment,
    gh_fetch_human_comments,
    gh_merge_pr,
    gh_post_comment,
    gh_push_branch,
    github_configured,
)
from .repo_map import build_repo_map
from .review_planner import plan_reviews
from .reviewer import run_all_reviews

log = logging.getLogger(__name__)


def _is_interactive() -> bool:
    """Return True only when stdin is a terminal AND we are the foreground process group."""
    if not sys.stdin.isatty():
        return False
    try:
        return os.getpgrp() == os.tcgetpgrp(sys.stdin.fileno())
    except OSError:
        return False


def _prompt(msg: str) -> str:
    """Print an interactive prompt and return the first char of the response, lowercased."""
    try:
        return input(msg).strip().lower()[:1]
    except (EOFError, KeyboardInterrupt):
        return "e"


def _resume_pr_fix_cycle(pr: dict, base_branch: str) -> None:
    """
    Checkout the task branch for an open PR, apply one fix cycle that addresses
    its human comments, then push and post updated AI reviews.
    """
    branch = pr["headRefName"]
    pr_number = pr["number"]
    task_id = branch.removeprefix("task/")

    # Reconstruct task from PR metadata (body format: description + \n\nCloses... + \n\n---\n...)
    raw_body = pr.get("body", "")
    description = raw_body.split("\n\n---\n")[0].split("\nCloses #")[0].strip()
    task = {
        "id": task_id,
        "title": pr["title"],
        "description": description or pr["title"],
        "files": [],
    }

    log.info("Resuming PR #%d — branch %s", pr_number, branch)

    # Bring the branch local
    _run(config.GIT_CMD, ["fetch", "origin", branch], cwd=config.WORK_DIR, check=False)
    checkout = _run(config.GIT_CMD, ["checkout", branch], cwd=config.WORK_DIR, check=False)
    if checkout.returncode != 0:
        r2 = _run(
            config.GIT_CMD, ["checkout", "-b", branch, f"origin/{branch}"],
            cwd=config.WORK_DIR, check=False,
        )
        if r2.returncode != 0:
            log.error("Could not checkout branch %s — skipping PR #%d", branch, pr_number)
            return

    # Collect files changed on this branch so the LLM has verbatim content
    diff_out = _run(
        config.GIT_CMD, ["diff", "--name-only", f"{base_branch}...HEAD"],
        cwd=config.WORK_DIR, check=False,
    )
    current_files: list[dict] = []
    for fp in diff_out.stdout.strip().splitlines():
        p = config.WORK_DIR / fp
        if p.exists():
            current_files.append({"path": fp, "content": p.read_text(encoding="utf-8")})

    try:
        pr_context = gh_fetch_human_comments(pr_number)
        fix_result = apply_fixes(task, current_files, reviews=[], pr_context=pr_context)

        fix_new = filter_gitignored(fix_result.get("new_files", []))
        fix_edits = split_large_edits(
            fix_result.get("edits", []), config.WORK_DIR, config.MAX_EDIT_SEARCH_LINES
        )
        write_files(fix_new)
        failed = apply_edits(fix_edits, config.WORK_DIR)
        if failed:
            corrected = retry_edits_with_llm(failed, config.WORK_DIR)
            apply_edits(corrected, config.WORK_DIR)

        sha = commit_all(f"[{task_id}] address PR #{pr_number} comments")
        if sha is None:
            log.info("PR #%d — no changes produced, nothing to push", pr_number)
            return

        gh_push_branch(branch)

        diff = get_diff(base_branch)
        review_cfg = {**config.REVIEW_TOML, "branch": branch, "cycle_tool_results": []}
        review_plan = None
        if config.REVIEW_PLAN_ENABLED:
            review_plan = plan_reviews(diff, task, build_repo_map(config.WORK_DIR), review_cfg)
        reviews = run_all_reviews(diff, task, cycle=1, cfg=review_cfg, review_plan=review_plan)
        total_score = sum(r.get("score", 0) for r in reviews)

        for review in reviews:
            gh_post_comment(pr_number, format_review_comment(review, cycle=1))
            log.info("  Posted [%s] review to PR #%d", review.get("perspective"), pr_number)
        gh_post_comment(pr_number, format_cycle_summary_comment(1, reviews, total_score))
        log.info("PR #%d — fix cycle complete, reviews posted", pr_number)

    except Exception:
        log.exception("Error while resuming PR #%d — skipping", pr_number)


def resume_open_prs(base_branch: str) -> bool:
    """
    Check for open vipr PRs from previous runs and prompt the user for each.

    - PRs with human comments  → offer to run a fix cycle addressing them.
    - PRs without comments     → offer to merge, skip, or exit.

    Returns True if the user chose to exit vipr.
    """
    if not github_configured() or not _is_interactive():
        return False

    log.info("Checking for open vipr PR(s) from previous runs...")
    open_prs = find_open_vipr_prs()
    if not open_prs:
        log.info("No open vipr PR(s) found.")
        return False

    # Fetch and count human comments for each PR upfront
    enriched = []
    for pr in open_prs:
        human = gh_fetch_human_comments(pr["number"])
        n = human.count("\n\n---\n\n") + 1 if human.strip() else 0
        enriched.append({**pr, "_human_comments": human, "_n_comments": n})

    width = 62
    print(f"\n{'=' * width}")
    print("OPEN VIPR PR(S) FROM PREVIOUS RUN(S)")
    print(f"{'=' * width}")
    for p in enriched:
        note = f"{p['_n_comments']} human comment(s)" if p["_n_comments"] else "no human comments"
        print(f"  PR #{p['number']:<5}  [{p['headRefName']}]  {p['title']}")
        print(f"              → {note}")
    print(f"{'─' * width}")

    for p in enriched:
        pr_number = p["number"]
        branch = p["headRefName"]

        if p["_n_comments"]:
            ans = _prompt(
                f"\nPR #{pr_number} [{branch}] has {p['_n_comments']} human comment(s).\n"
                "  Address them now? [y=yes / n=skip / e=exit]: "
            )
            if ans == "e":
                return True
            if ans == "y":
                _resume_pr_fix_cycle(p, base_branch)
        else:
            ans = _prompt(
                f"\nPR #{pr_number} [{branch}] — no human comments.\n"
                "  [m=merge now / s=skip / e=exit]: "
            )
            if ans == "e":
                return True
            if ans == "m":
                if gh_merge_pr(pr_number):
                    print(f"  Merged PR #{pr_number}.")
                else:
                    print("  Merge failed — left open.")

    print(f"\n{'─' * width}")
    return False
