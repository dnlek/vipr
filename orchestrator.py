import json
import logging
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

# ... existing imports ...

log = logging.getLogger(__name__)

# ... existing constants ...

# ── Prerequisite PR checking ───────────────────────────────────────────────────

def load_prerequisites_config() -> dict:
    """Load prerequisite PR configuration from .github/review-config.json."""
    config_path = Path(".github/review-config.json")
    if config_path.exists():
        with open(config_path) as f:
            return json.load(f)
    return {}


def check_prerequisites(task: dict, pr_number: int | None = None) -> list[str]:
    """Check for prerequisite PRs that need to be merged before this PR.
    
    Returns a list of prerequisite PR numbers that are not yet merged.
    """
    config = load_prerequisites_config()
    prereq_config = config.get("prerequisites", {})
    
    if not prereq_config.get("check_before_review", False):
        return []
    
    # Check task metadata for prerequisite PRs
    prerequisite_prs = task.get("prerequisite_prs", [])
    if not prerequisite_prs:
        # Try to extract from task description/title
        task_text = f"{task.get('title', '')} {task.get('description', '')}"
        # Look for PR references like #123, PR#456, etc.
        import re
        pr_refs = re.findall(r'(?:PR|#)(\d+)', task_text)
        prerequisite_prs = [int(pr) for pr in pr_refs if int(pr) != pr_number]
    
    if not prerequisite_prs:
        return []
    
    # Check which prerequisite PRs are not yet merged
    unmerged_prs = []
    for pr_num in prerequisite_prs:
        try:
            # Check if PR is merged using gh CLI
            result = subprocess.run(
                ["gh", "pr", "view", str(pr_num), "--json", "state"],
                capture_output=True,
                text=True,
                check=False
            )
            if result.returncode == 0:
                pr_state = json.loads(result.stdout).get("state", "")
                if pr_state != "MERGED":
                    unmerged_prs.append(pr_num)
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            # If we can't check, assume it needs review
            unmerged_prs.append(pr_num)
    
    return unmerged_prs


def format_prerequisite_comment(unmerged_prs: list[int], cycle: int) -> str:
    """Format a comment about prerequisite PRs."""
    if not unmerged_prs:
        return ""
    
    pr_list = ", ".join(f"#{pr}" for pr in unmerged_prs)
    return (
        f"## ⚠️ Prerequisite PRs Not Yet Merged (Cycle {cycle})\n\n"
        f"The following PRs should be merged before this PR can be fully reviewed:\n\n"
        f"- {pr_list}\n\n"
        f"Please merge these PRs first, then re-request review."
    )


# ... existing code ...

# ── Task orchestration ─────────────────────────────────────────────────────────

def run_task(task: dict, base_branch: str, pr_base: str | None = None) -> dict:
    sep = "=" * 62
    log.info("\n%s\nTask [%s]: %s\n%s", sep, task["id"], task["title"], sep)
    branch = f"task/{task['id']}"
    create_task_branch(branch, base_branch)

    use_gh = github_configured()
    pr_number: int | None = None
    pr_url = ""

    cycles: list[dict] = []
    current_files: list[dict] = []

    for cycle in range(1, MAX_CYCLES + 1):
        log.info("\n--- Cycle %d/%d ---", cycle, MAX_CYCLES)

        if not cycles:
            result = implement(task)
        else:
            pr_context = gh_fetch_pr_comments(pr_number) if use_gh and pr_number else None
            result = apply_fixes(task, current_files, cycles[-1]["reviews"], pr_context=pr_context)

        new_files = result.get("files", [])
        if not new_files:
            log.warning("No files produced in cycle %d — skipping (will retry implement)", cycle)
            continue

        current_files = merge_files(current_files, new_files)

        sha = commit_all(f"[{task['id']}] cycle {cycle}: {result.get('summary', 'update')}")
        if sha is None and cycle > 1:
            log.info("No file changes detected — stopping early")
            break

        # Run lint/tests before pushing
        run_pre_push_checks()

        # Push branch and open/update PR
        if use_gh:
            try:
                gh_push_branch(branch)
                if pr_number is None:
                    pr_number, pr_url = gh_create_or_get_pr(branch, pr_base or base_branch, task)
                    log.info("PR: %s", pr_url)
            except subprocess.CalledProcessError as exc:
                log.warning("GitHub push/PR failed (%s) — falling back to local reviews", exc)
                use_gh = False

        # Check for prerequisite PRs
        unmerged_prs = check_prerequisites(task, pr_number)
        prereq_comment = format_prerequisite_comment(unmerged_prs, cycle)
        
        if prereq_comment and use_gh and pr_number:
            gh_post_comment(pr_number, prereq_comment)
            log.info("  Posted prerequisite PR comment to PR #%d", pr_number)

        diff = get_diff(base_branch)
        log.info("Running code reviews...")
        reviews = run_all_reviews(diff, task, cycle)

        # Post reviews to PR or save locally
        total_score = save_cycle(
            task["id"], cycle, result, reviews, save_review_files=not use_gh
        )
        avg_score = total_score / len(reviews) if reviews else 0.0

        if use_gh and pr_number:
            for review in reviews:
                gh_post_comment(pr_number, format_review_comment(review, cycle))
                log.info("  Posted [%s] review to PR #%d", review.get("perspective"), pr_number)
            gh_post_comment(pr_number, format_cycle_summary_comment(cycle, reviews, total_score))

        cycles.append(
            {"cycle": cycle, "total_score": total_score, "avg_score": avg_score, "reviews": reviews, "sha": sha},
        )

        if avg_score <= THRESHOLD:
            log.info("Avg score %.1f <= threshold %.1f — PR APPROVED", avg_score, THRESHOLD)
            if use_gh and pr_number:
                gh_post_comment(
                    pr_number,
                    f"## ✅ PR Approved\n\n"
                    f"Avg score: **{avg_score:.1f}/10.0**"
                    f" ≤ threshold {THRESHOLD:.1f} "
                    f"(total: {total_score}/{len(reviews) * 10}, {len(reviews)} reviewer(s)).\n\n"
                    f"All {cycle} review cycle(s) complete.",
                )
            return save_task_summary(task, cycles, "good_to_go")

        remaining = MAX_CYCLES - cycle
        suffix = f" — {remaining} cycle(s) remaining" if remaining else " — max cycles reached"
        log.info("Avg score %.1f > %.1f%s", avg_score, THRESHOLD, suffix)

    last_cycle = cycles[-1] if cycles else {}
    final_score = last_cycle.get("total_score", 999)
    final_avg = last_cycle.get("avg_score", 999.0)
    last_reviews = last_cycle.get("reviews", [])
    status = "good_to_go" if final_avg <= THRESHOLD else "needs_work"

    if use_gh and pr_number and status == "needs_work":
        issue_num = task.get("_github_issue_number")
        if issue_num:
            gh_label_issue(issue_num, "question")

        remaining_items = []
        for r in last_reviews:
            if r.get("verdict") != "approve":
                for item in r.get("action_items", []):
                    if isinstance(item, dict):
                        loc = item.get("file", "?")
                        if item.get("line"):
                            loc += f":{item['line']}"
                        remaining_items.append(
                            f"- `{loc}` [{r.get('perspective')}] {item.get('problem', '')}"
                        )
        items_block = ("\n" + "\n".join(remaining_items)) if remaining_items else "\n*(no specific items recorded)*"

        gh_post_comment(
            pr_number,
            f"## ⚠️ Needs human review — max cycles reached\n\n"
            f"After {MAX_CYCLES} cycle(s) the avg score is still **{final_avg:.1f}/10.0**"
            f" (threshold: {THRESHOLD:.1f}).\n\n"
            f"**Unresolved issues:**{items_block}\n\n"
            f"---\n"
            f"The originating issue has been labelled **`question`** and will be skipped on the next run.\n"
            f"To requeue: add a comment below with guidance, then remove the `question` label — "
            f"the agent will pick it up on the next run and incorporate your feedback.",
        )

    return save_task_summary(task, cycles, status)


# ... existing code ...
