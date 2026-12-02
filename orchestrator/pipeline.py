import json
import logging
from datetime import UTC, datetime

from . import config
from . import progress as _prog
from .editor import apply_edits, retry_edits_with_llm, split_large_edits
from .executor import (
    commit_all,
    create_task_branch,
    failures_have_actionable_output,
    filter_failures_lint_to_touched,
    filter_gitignored,
    get_diff,
    log_git_diff_stat,
    merge_files,
    run_tools,
    squash_branch_commits,
    write_files,
)
from .fixes import (
    _prioritize_paths_for_tool_fix,  # noqa: F401  re-exported for tests
    apply_fixes,
    apply_tool_fixes,
)
from .github import (
    format_cycle_summary_comment,
    format_review_comment,
    gh_create_or_get_pr,
    gh_post_comment,
    gh_push_branch,
    github_configured,
)
from .implement import ASK_SYSTEM, IMPL_SYSTEM, _implement_via_planner_ask, implement  # noqa: F401
from .repo_map import build_repo_map
from .review_planner import plan_reviews
from .reviewer import run_all_reviews
from .syntax_check import SOURCE_SYNTAX_SUFFIXES, check_syntax

log = logging.getLogger(__name__)


def save_task_summary(task: dict, cycles: list[dict], status: str) -> dict:
    out = config.REVIEWS_DIR / task["id"]
    out.mkdir(parents=True, exist_ok=True)
    summary = {
        "task_id": task["id"],
        "task_title": task["title"],
        "status": status,
        "good_to_go": status == "good_to_go",
        "completed_at": datetime.now(UTC).isoformat(),
        "cycles_completed": len(cycles),
        "scores_per_cycle": [c["total_score"] for c in cycles],
        "avg_scores_per_cycle": [round(c.get("avg_score", 0.0), 2) for c in cycles],
        "final_score": cycles[-1]["total_score"] if cycles else None,
        "final_avg_score": round(cycles[-1].get("avg_score", 0.0), 2) if cycles else None,
        "threshold": config.THRESHOLD,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    log.info("Task %s → %s", task["id"], status)
    return summary


def run_ask_qa(tasks: list[dict]) -> None:
    """Run a read-only tool loop per task; print the model's ``answer`` field to stdout."""
    from .agent_loop import run_agent_loop
    from .tools import ASK_TOOLS, build_tools_prompt

    ask_system = (
        ASK_SYSTEM
        + "\n\nUse tools to inspect the repository before answering.\n\n"
        + build_tools_prompt(ASK_TOOLS)
    )
    _prog.phase_detail("Ask mode — read/search tools only; final reply must be JSON with answer")

    for i, task in enumerate(tasks, start=1):
        log.info("Ask %d/%d [%s]: %s", i, len(tasks), task["id"], task["title"])
        user_msg = f"Question: {task['title']}\n\n{task.get('description', '')}"
        if config.PROJECT_PROFILE is not None:
            profile_ctx = config.PROJECT_PROFILE.as_context_str()  # type: ignore[union-attr]
            if profile_ctx:
                user_msg += f"\n\n{profile_ctx}"
        user_msg += (
            "\n\nRanked Python paths are not inlined here. Call the repo_map tool if you "
            'need an overview (optional args: {"keyword": "substring"} — matches in path or '
            "source rank first, then by hit count and inbound import frequency)."
        )
        if config.PROJECT_CONTEXT:
            user_msg = (
                "PROJECT ARCHITECTURE AND CONSTRAINTS (read carefully):\n"
                f"{config.PROJECT_CONTEXT}\n\n{'─'*60}\n\n{user_msg}"
            )
        messages = [
            {"role": "system", "content": ask_system},
            {"role": "user", "content": user_msg},
        ]
        branch = f"ask/{task['id']}"
        result = run_agent_loop(
            messages,
            work_dir=config.WORK_DIR,
            branch=branch,
            task_id=task["id"],
            tag="ask",
            role="ask",
        )
        if not result or not isinstance(result, dict):
            log.error("Ask mode: no parseable result for task %s", task["id"])
            print("(no answer — model did not return valid JSON)")
            continue
        answer = result.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            log.error('Ask mode: missing or empty "answer" for task %s', task["id"])
            print('(no answer — JSON did not include a non-empty "answer" string)')
            continue
        if len(tasks) > 1 and i > 1:
            print("\n---\n")
        print(answer)
        sources = result.get("sources")
        if isinstance(sources, list) and sources:
            paths = [
                str((s or {}).get("path", "")).strip()
                for s in sources
                if isinstance(s, dict) and (s.get("path") or s.get("note"))
            ]
            if paths:
                log.info("Ask sources (%d): %s", len(paths), ", ".join(paths[:30]))


def _maybe_browser_repro(task: dict) -> None:
    """Opt-in (``[review] browser_repro``): reproduce a UI bug, append result to description."""
    if not config.REVIEW_TOML.get("review", {}).get("browser_repro"):
        return
    reviewers = config.REVIEW_TOML.get("reviewers", [])
    pw = next((r["playwright"] for r in reviewers if r.get("playwright")), None)
    if not pw:
        return
    try:
        from . import browser_repro

        issue = f"{task['title']}\n\n{task.get('description', '')}"
        res = browser_repro.run_browser_repro(issue, pw)
        task["description"] = (
            f"{task.get('description', '')}\n\nBrowser repro: {res['reproduced']} — "
            f"{res['evidence']}; steps: {json.dumps(res['steps'])}"
        )
    except Exception as exc:
        log.warning("Browser repro failed: %s", exc)


def run_task(task: dict, base_branch: str, pr_base: str | None = None) -> dict:
    sep = "=" * 62
    log.info("\n%s\nTask [%s]: %s\n%s", sep, task["id"], task["title"], sep)
    branch = f"task/{task['id']}"
    if config.GIT_ENABLED:
        create_task_branch(branch, base_branch)

    use_gh = config.GIT_ENABLED and github_configured()
    pr_number: int | None = None
    pr_url = ""

    cycles: list[dict] = []
    current_files: list[dict] = []

    def _squash_and_push() -> None:
        if not cycles:
            return
        subject = f"[{task['id']}] {task['title']}"
        bodies = "\n".join(f"- {c['summary']}" for c in cycles if c.get("summary"))
        msg = f"{subject}\n\n{bodies}" if bodies else subject
        squash_branch_commits(base_branch, msg)
        if use_gh and pr_number:
            try:
                gh_push_branch(branch, force=True)
            except Exception as exc:
                log.warning("Force push after squash failed: %s", exc)

    for cycle in range(1, config.MAX_CYCLES + 1):
        log.info("\n--- Cycle %d/%d ---", cycle, config.MAX_CYCLES)

        if not cycles:
            _maybe_browser_repro(task)
            result = implement(task)
        else:
            from .github import gh_fetch_pr_comments
            pr_context = gh_fetch_pr_comments(pr_number) if use_gh and pr_number else None
            result = apply_fixes(task, current_files, cycles[-1]["reviews"], pr_context=pr_context)

        if result.get("ask_completed"):
            log.info(
                "Task finished as planner Q&A — no edits or reviews; answer was printed to stdout."
            )
            return save_task_summary(
                task,
                [{
                    "cycle": 1,
                    "total_score": 0.0,
                    "avg_score": 0.0,
                    "reviews": [],
                    "sha": None,
                    "summary": result.get("summary", ""),
                }],
                "good_to_go",
            )

        raw_new_files = filter_gitignored(result.get("new_files", []))
        raw_edits = result.get("edits", [])

        if not raw_new_files and not raw_edits:
            log.warning("No files or edits produced in cycle %d — skipping", cycle)
            continue

        write_files(raw_new_files)

        split_edits = split_large_edits(raw_edits, config.WORK_DIR, config.MAX_EDIT_SEARCH_LINES)
        failed_edits = apply_edits(split_edits, config.WORK_DIR)
        if failed_edits:
            corrected = retry_edits_with_llm(failed_edits, config.WORK_DIR)
            still_failed = apply_edits(corrected, config.WORK_DIR)
            if still_failed:
                log.warning("Could not apply %d edit(s) after LLM retry", len(still_failed))

        log_git_diff_stat(config.WORK_DIR)

        # Refresh current_files so apply_fixes in the next cycle sees up-to-date content
        def _refresh_edits(edits: list[dict]) -> list[dict]:
            return [
                {"path": ep, "content": (config.WORK_DIR / ep).read_text(encoding="utf-8")}
                for ep in {e["path"] for e in edits}
                if (config.WORK_DIR / ep).exists()
            ]

        current_files = merge_files(current_files, raw_new_files + _refresh_edits(split_edits))

        # ── Syntax validation + cycle tools + fix loop ───────────────────────
        # All .py paths written this cycle (lint / tool-fix scope); grows if the fix loop adds more.
        validated_py: list[str] = (
            [f["path"] for f in raw_new_files if f["path"].endswith(".py")]
            + [e["path"] for e in split_edits if e["path"].endswith(".py")]
        )
        syntax_paths: list[str] = list(
            dict.fromkeys(
                [f["path"] for f in raw_new_files if f["path"].endswith(SOURCE_SYNTAX_SUFFIXES)]
                + [e["path"] for e in split_edits if e["path"].endswith(SOURCE_SYNTAX_SUFFIXES)]
            )
        )
        cycle_tool_results: list[dict] = []

        def _collect_failures(syntax_paths: list[str] = syntax_paths) -> list[dict]:
            nonlocal cycle_tool_results
            syntax = check_syntax(syntax_paths, config.WORK_DIR, config.PROJECT_PROFILE)
            if syntax:
                log.info(
                    "Syntax check: %d error(s) — %s",
                    len(syntax), [s["stderr"].splitlines()[0] for s in syntax],
                )
            tool_fails: list[dict] = []
            if config.CYCLE_TOOLS:
                log.info("Running cycle tools...")
                cycle_tool_results = run_tools(
                    config.CYCLE_TOOLS, config.WORK_DIR, branch, task["id"]
                )
                tool_fails = [t for t in cycle_tool_results if t["exit_code"] != 0]
            return syntax + tool_fails

        failures = _collect_failures()
        for attempt in range(1, config.MAX_TOOL_FIX_ATTEMPTS + 1):
            if not failures:
                break
            failures_for_fix = filter_failures_lint_to_touched(failures, validated_py)
            if not failures_have_actionable_output(failures_for_fix):
                if failures_have_actionable_output(failures) and all(
                    f.get("exit_code", 0) != 0 and "lint" in (f.get("name") or "").lower()
                    for f in failures
                ):
                    log.warning(
                        "Lint reported problems only outside files edited this cycle — "
                        "skipping automated tool-fix. Address those files locally, adjust "
                        "[cycle].tools scope, or say explicitly to fix repo-wide lint."
                    )
                break
            log.info(
                "Failures (%d) — fix attempt %d/%d: %s",
                len(failures_for_fix), attempt, config.MAX_TOOL_FIX_ATTEMPTS,
                [f["name"] for f in failures_for_fix],
            )
            for f in failures_for_fix:
                log.warning(
                    "Failure output — %s (exit %s)\nstdout:\n%s\nstderr:\n%s",
                    f.get("name", "?"),
                    f.get("exit_code"),
                    f.get("stdout") or "(empty)",
                    f.get("stderr") or "(empty)",
                )
            fix = apply_tool_fixes(task, failures_for_fix, touched_py=validated_py)
            fix_new = filter_gitignored(fix.get("new_files", []))
            fix_edits = split_large_edits(
                fix.get("edits", []), config.WORK_DIR, config.MAX_EDIT_SEARCH_LINES
            )
            write_files(fix_new)
            fix_failed = apply_edits(fix_edits, config.WORK_DIR)
            if fix_failed:
                corrected = retry_edits_with_llm(fix_failed, config.WORK_DIR)
                apply_edits(corrected, config.WORK_DIR)
            log_git_diff_stat(config.WORK_DIR)
            current_files = merge_files(current_files, fix_new + _refresh_edits(fix_edits))
            for fp in (
                [f["path"] for f in fix_new if f["path"].endswith(".py")]
                + [e["path"] for e in fix_edits if e["path"].endswith(".py")]
            ):
                if fp not in validated_py:
                    validated_py.append(fp)
            for fp in (
                [f["path"] for f in fix_new if f["path"].endswith(SOURCE_SYNTAX_SUFFIXES)]
                + [e["path"] for e in fix_edits if e["path"].endswith(SOURCE_SYNTAX_SUFFIXES)]
            ):
                if fp not in syntax_paths:
                    syntax_paths.append(fp)
            failures = _collect_failures()

        if failures:
            log.warning(
                "Still failing after %d fix attempt(s): %s",
                config.MAX_TOOL_FIX_ATTEMPTS, [f["name"] for f in failures],
            )
        # ─────────────────────────────────────────────────────────────────────

        sha = None
        if config.GIT_ENABLED:
            sha = commit_all(f"[{task['id']}] cycle {cycle}: {result.get('summary', 'update')}")
            if sha is None and cycle > 1:
                log.info("No file changes detected — stopping early")
                break

        if use_gh:
            try:
                gh_push_branch(branch)
                if pr_number is None:
                    pr_number, pr_url = gh_create_or_get_pr(branch, pr_base or base_branch, task)
                    log.info("PR: %s", pr_url)
            except Exception as exc:
                log.warning("GitHub push/PR failed (%s) — falling back to local reviews", exc)
                use_gh = False

        diff = get_diff(base_branch)
        log.info("Running code reviews...")
        review_cfg = {
            **config.REVIEW_TOML,
            "branch": branch,
            "cycle_tool_results": cycle_tool_results,
            "cycle_touched_py": validated_py,
        }
        review_plan = None
        if config.REVIEW_PLAN_ENABLED:
            review_plan = plan_reviews(diff, task, build_repo_map(config.WORK_DIR), review_cfg)
        reviews = run_all_reviews(diff, task, cycle, cfg=review_cfg, review_plan=review_plan)

        from .storage import save_cycle
        total_score = save_cycle(
            task["id"], cycle, result, reviews,
            save_review_files=not use_gh, review_plan=review_plan,
        )
        avg_score = total_score / len(reviews) if reviews else 0.0

        if use_gh and pr_number:
            for review in reviews:
                gh_post_comment(pr_number, format_review_comment(review, cycle))
                log.info("  Posted [%s] review to PR #%d", review.get("perspective"), pr_number)
            gh_post_comment(pr_number, format_cycle_summary_comment(cycle, reviews, total_score))

        cycles.append({
            "cycle": cycle,
            "total_score": total_score,
            "avg_score": avg_score,
            "reviews": reviews,
            "sha": sha,
            "summary": result.get("summary", ""),
        })

        if use_gh and avg_score <= config.THRESHOLD:
            log.info("Avg score %.1f <= threshold %.1f — PR APPROVED", avg_score, config.THRESHOLD)
            _squash_and_push()
            if use_gh and pr_number:
                gh_post_comment(
                    pr_number,
                    f"## ✅ PR Approved\n\n"
                    f"Avg score: **{avg_score:.1f}/10.0**"
                    f" ≤ threshold {config.THRESHOLD:.1f} "
                    f"(total: {total_score}/{len(reviews) * 10}, {len(reviews)} reviewer(s)).\n\n"
                    f"All {cycle} review cycle(s) complete.",
                )
            return save_task_summary(task, cycles, "good_to_go")

        remaining = config.MAX_CYCLES - cycle
        suffix = f" — {remaining} cycle(s) remaining" if remaining else " — max cycles reached"
        log.info("Avg score %.1f > %.1f%s", avg_score, config.THRESHOLD, suffix)

    last_cycle = cycles[-1] if cycles else {}
    final_avg = last_cycle.get("avg_score", 999.0)
    final_score = last_cycle.get("total_score", 999)
    last_reviews = last_cycle.get("reviews", [])
    status = "good_to_go" if final_avg <= config.THRESHOLD else "needs_work"

    _squash_and_push()

    if use_gh and pr_number and status == "needs_work":
        gh_post_comment(
            pr_number,
            f"## ⚠️ Max cycles reached\n\n"
            f"Final avg score: **{final_avg:.1f}/10.0**"
            f" (total: {final_score}/{len(last_reviews) * 10}, {len(last_reviews)} reviewer(s))"
            f" — still above threshold {config.THRESHOLD:.1f}.\n\n"
            "Manual review required.",
        )

    return save_task_summary(task, cycles, status)
