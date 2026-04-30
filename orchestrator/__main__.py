import argparse
import json
import logging
import os
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path

from . import config
from .config import DEFAULT_MAX_CYCLES, DEFAULT_MODEL, DEFAULT_THRESHOLD, load_config_file
from .editor import apply_edits, retry_edits_with_llm, split_large_edits
from .executor import (
    _run,
    check_python_syntax,
    commit_all,
    create_task_branch,
    ensure_git_repo,
    filter_gitignored,
    get_diff,
    merge_files,
    run_tools,
    squash_branch_commits,
    write_files,
)
from .repo_map import build_repo_map
from .planner import plan_task
from .github import (
    detect_github_owner_repo,
    fetch_github_issues,
    find_open_lopr_prs,
    format_cycle_summary_comment,
    format_review_comment,
    gh_create_or_get_pr,
    gh_fetch_human_comments,
    gh_merge_pr,
    gh_post_comment,
    gh_push_branch,
    github_configured,
)
from .autodetect import detect_project
from . import progress as _prog
from .progress import StatusAwareHandler
from .llm import check_ollama, load_project_docs, ollama_chat_json
from .reviewer import run_all_reviews

log = logging.getLogger(__name__)

IMPL_SYSTEM = """\
You are an expert software engineer. Implement the task completely and correctly.
Be concise: no explanations, no comments in code unless essential, no filler text.

Output rules:
- Files that do NOT yet exist → "new_files" with full content.
- Files that already exist (visible in the repo map) → "edits" with search/replace blocks.
  * "search" MUST be an EXACT verbatim substring copied from the current file content.
  * Include enough surrounding lines so the block is unique in the file.
  * "replace" is the complete replacement for that block.
  * Prefer MANY small edits over ONE large edit — one edit per logical change.
  * Keep "search" under 15 lines; if a change spans more, split it into multiple edits.
  * Never include unchanged lines beyond what's needed to make the block unique.

Return ONLY a valid JSON object — no prose, no markdown outside the JSON:
{
  "new_files": [
    {"path": "relative/path/from/project/root.ext", "content": "<full file content>"}
  ],
  "edits": [
    {"path": "relative/path/existing.py", "search": "<exact verbatim text>", "replace": "<replacement>"}
  ],
  "summary": "one-line description of what was implemented",
  "notes": "one sentence: key decisions or trade-offs only"
}"""

FIX_SYSTEM = """\
You are an expert software engineer addressing code review feedback.
Be concise: change only what the feedback requires, no extra refactoring.

Output rules:
- New files → "new_files" with full content.
- Changes to existing files → "edits" with search/replace blocks.
  * "search" MUST be an EXACT verbatim substring of the current file content shown below.
  * Include enough surrounding lines so the block is unique in the file.
  * "replace" is the complete replacement for that block.
  * Prefer MANY small edits over ONE large edit — one edit per logical change.
  * Keep "search" under 15 lines; if a change spans more, split it into multiple edits.
  * Never include unchanged lines beyond what's needed to make the block unique.

Return ONLY a valid JSON object:
{
  "new_files": [
    {"path": "relative/path", "content": "<complete new file content>"}
  ],
  "edits": [
    {"path": "relative/path/existing.py", "search": "<exact verbatim text>", "replace": "<replacement>"}
  ],
  "summary": "one-line description of what changed",
  "addressed": ["one-sentence description per fix"],
  "deferred": ["one-sentence reason per deferred item"]
}"""

TOOL_FIX_SYSTEM = """\
You are an expert software engineer. Tool execution produced errors that must be fixed.
The tool output below is ground truth — fix exactly what it reports, nothing more.
Use the file content provided to write exact verbatim search strings.

Output rules:
- Changes to existing files → "edits" with search/replace blocks.
  * "search" MUST be an EXACT verbatim substring of the file content shown.
  * Include enough surrounding lines so the block is unique.
  * Prefer MANY small edits over ONE large edit — one edit per error/fix.
  * Keep "search" under 15 lines; split larger changes into multiple edits.
- New files if genuinely required → "new_files" with full content.

Return ONLY a valid JSON object:
{
  "new_files": [
    {"path": "relative/path", "content": "<full content>"}
  ],
  "edits": [
    {"path": "relative/path/existing.py", "search": "<exact verbatim text>", "replace": "<replacement>"}
  ],
  "summary": "one-line description of what was fixed"
}"""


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
            "Set --git-cmd or [commands] git in .orchestrator.toml"
        )
    else:
        log.info("git OK: %s", r.stdout.strip())

    if need_gh:
        r = _run(config.GH_CMD, ["--version"], check=False)
        if r.returncode != 0:
            errors.append(
                f"gh command not found: '{config.GH_CMD}'. "
                "Install from cli.github.com or set --gh-cmd / [commands] gh in .orchestrator.toml"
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


def implement(task: dict) -> dict:
    log.info("Implementing: %s", task["title"])
    repo_map = build_repo_map(config.WORK_DIR)

    # Planning pass: identifies which files to touch and the approach.
    # The plan's file list drives targeted file content loading, keeping context small.
    plan = plan_task(task, repo_map)

    # Load full content only for files the planner identified + any explicitly listed in task.
    files_to_load: list[str] = list(plan["files_to_touch"])
    for fp in task.get("files", []):
        if fp not in files_to_load:
            files_to_load.append(fp)

    context_blocks = ""
    for fp in files_to_load:
        p = config.WORK_DIR / fp
        if p.exists():
            context_blocks += f"\n\n--- {fp} (existing) ---\n{p.read_text(encoding='utf-8')}"

    user_msg = f"Task: {task['title']}\n\n{task['description']}"
    if plan["approach"]:
        user_msg += f"\n\nApproach: {plan['approach']}"
    if plan["notes"]:
        user_msg += f"\nNotes: {plan['notes']}"
    if plan["new_files"]:
        user_msg += f"\nNew files to create: {', '.join(plan['new_files'])}"
    if config.PROJECT_PROFILE is not None:
        profile_ctx = config.PROJECT_PROFILE.as_context_str()  # type: ignore[union-attr]
        if profile_ctx:
            user_msg += f"\n\n{profile_ctx}"
    if repo_map:
        user_msg += f"\n\n{repo_map}"
    if context_blocks:
        user_msg += f"\n\nFile content (use verbatim for search strings):{context_blocks}"
    if config.PROJECT_CONTEXT:
        user_msg = (
            f"PROJECT ARCHITECTURE AND CONSTRAINTS (read carefully and follow strictly):\n"
            f"{config.PROJECT_CONTEXT}\n\n{'─'*60}\n\n{user_msg}"
        )

    if config.AGENT_TOOLS_ENABLED:
        from .agent_loop import run_agent_loop
        from .tools import build_tools_prompt, IMPLEMENT_TOOLS
        impl_system = (
            IMPL_SYSTEM
            + "\n\nUse tools to fetch additional context before producing edits.\n\n"
            + build_tools_prompt(IMPLEMENT_TOOLS)
        )
    else:
        impl_system = IMPL_SYSTEM

    messages = [
        {"role": "system", "content": impl_system},
        {"role": "user", "content": user_msg},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info(
        "  context: repo_map=%dch | file_ctx=%dch | proj_ctx=%dch | total≈%dtok | agent_tools=%s",
        len(repo_map), len(context_blocks), len(config.PROJECT_CONTEXT), total_chars // 4,
        config.AGENT_TOOLS_ENABLED,
    )

    if config.AGENT_TOOLS_ENABLED:
        branch = f"task/{task['id']}"
        result = run_agent_loop(
            messages, work_dir=config.WORK_DIR, branch=branch, task_id=task["id"], tag="implement"
        )
    else:
        result = ollama_chat_json(messages, tag="implement")
    if not result:
        log.info("Implementation returned no result — skipping cycle")
        return {"new_files": [], "edits": [], "summary": "parse error", "notes": ""}

    # Backward compat: old format used a "files" key
    if "files" in result and "new_files" not in result and "edits" not in result:
        log.info("LLM returned old 'files' format — treating as new_files")
        result["new_files"] = result.pop("files")

    if "new_files" not in result and "edits" not in result:
        log.info("Implementation returned no files or edits — skipping cycle")
        return {"new_files": [], "edits": [], "summary": "parse error", "notes": ""}

    log.info(
        "  implement result: %d new file(s), %d edit(s) — %s",
        len(result.get("new_files", [])), len(result.get("edits", [])), result.get("summary", ""),
    )
    return result


def apply_fixes(
    task: dict,
    current_files: list[dict],
    reviews: list[dict],
    pr_context: str | None = None,
) -> dict:
    log.info("Applying fixes from review feedback")
    # Full file content is kept here so the LLM can write accurate verbatim search strings.
    files_text = "\n\n".join(f"--- {f['path']} ---\n{f['content']}" for f in current_files)
    repo_map = build_repo_map(config.WORK_DIR)

    if pr_context:
        review_text = f"PR review comments (from GitHub):\n\n{pr_context}"
        log.info("  fix context source: GitHub PR comments (%dch)", len(pr_context))
    else:
        review_text = ""
        n_requesting = 0
        for r in reviews:
            if r.get("verdict") == "approve":
                continue
            n_requesting += 1
            review_text += (
                f"\n## {r.get('role', r.get('perspective'))} (score {r.get('score')}/10)\n"
            )
            for item in r.get("action_items", []):
                if isinstance(item, dict):
                    review_text += f"  Issue: {item.get('problem', '')}\n"
                    if item.get("fix"):
                        review_text += f"  Fix: {item['fix']}\n"
                else:
                    review_text += f"  Issue: {item}\n"
        if not review_text.strip():
            review_text = "(all reviewers approved — no changes needed)"
        log.info("  fix context source: %d reviewer(s) requesting changes", n_requesting)

    sep = "─" * 60
    arch_prefix = (
        f"PROJECT ARCHITECTURE AND CONSTRAINTS (follow strictly):\n{config.PROJECT_CONTEXT}\n\n{sep}\n\n"
        if config.PROJECT_CONTEXT
        else ""
    )
    repo_map_block = f"{repo_map}\n\n" if repo_map else ""
    messages = [
        {"role": "system", "content": FIX_SYSTEM},
        {"role": "user", "content": (
            f"{arch_prefix}"
            f"{repo_map_block}"
            f"Task: {task['title']}\n\n"
            f"Current file content (use verbatim text for search strings):\n{files_text}\n\n"
            f"Review feedback to address:\n{review_text}"
        )},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info(
        "  context: repo_map=%dch | files=%dch | review=%dch | total≈%dtok",
        len(repo_map), len(files_text), len(review_text), total_chars // 4,
    )

    result = ollama_chat_json(messages, temperature=0.15, tag="fix")
    if not result:
        log.warning("Fix response did not parse — skipping")
        return {"new_files": [], "edits": [], "summary": "parse error"}

    # Backward compat
    if "files" in result and "new_files" not in result and "edits" not in result:
        log.info("LLM returned old 'files' format in fix — treating as new_files")
        result["new_files"] = result.pop("files")

    if "new_files" not in result and "edits" not in result:
        log.warning("Fix response contained no new_files or edits — skipping")
        return {"new_files": [], "edits": [], "summary": "parse error"}

    log.info(
        "  fix result: %d new file(s), %d edit(s) — %s",
        len(result.get("new_files", [])), len(result.get("edits", [])), result.get("summary", ""),
    )
    return result


def apply_tool_fixes(task: dict, failures: list[dict]) -> dict:
    log.info("Requesting tool-failure fixes for: %s", [f["name"] for f in failures])
    repo_map = build_repo_map(config.WORK_DIR)

    # Extract file paths mentioned in failure output and include their content
    import re as _re
    mentioned: set[str] = set()
    for f in failures:
        for text in (f.get("stdout", ""), f.get("stderr", "")):
            for m in _re.finditer(r"([\w./\\-]+\.py)(?::\d+)?", text):
                mentioned.add(m.group(1))

    file_contexts = ""
    for fp in sorted(mentioned):
        p = config.WORK_DIR / fp
        if p.exists():
            file_contexts += f"\n\n--- {fp} ---\n{p.read_text(encoding='utf-8')}"

    failures_text = ""
    for f in failures:
        failures_text += f"\n### {f['name']} (exit {f['exit_code']})\n"
        if f.get("stdout"):
            failures_text += f"```stdout\n{f['stdout']}\n```\n"
        if f.get("stderr"):
            failures_text += f"```stderr\n{f['stderr']}\n```\n"

    repo_map_block = f"{repo_map}\n\n" if repo_map else ""
    messages = [
        {"role": "system", "content": TOOL_FIX_SYSTEM},
        {"role": "user", "content": (
            f"{repo_map_block}"
            f"Task: {task['title']}\n\n"
            f"Tool failures to fix (ground truth):\n{failures_text}"
            f"{file_contexts}"
        )},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info(
        "  tool-fix context: %d failing tool(s) | %d file(s) from errors | total≈%dtok",
        len(failures), len(mentioned), total_chars // 4,
    )

    result = ollama_chat_json(messages, temperature=0.1, tag="tool-fix")
    if not result:
        log.warning("Tool fix response did not parse — no changes")
        return {"new_files": [], "edits": [], "summary": "parse error"}
    if "files" in result and "new_files" not in result and "edits" not in result:
        result["new_files"] = result.pop("files")
    log.info(
        "  tool-fix result: %d new file(s), %d edit(s) — %s",
        len(result.get("new_files", [])), len(result.get("edits", [])), result.get("summary", ""),
    )
    return result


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
            result = implement(task)
        else:
            from .github import gh_fetch_pr_comments
            pr_context = gh_fetch_pr_comments(pr_number) if use_gh and pr_number else None
            result = apply_fixes(task, current_files, cycles[-1]["reviews"], pr_context=pr_context)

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

        # Refresh current_files so apply_fixes in the next cycle sees up-to-date content
        def _refresh_edits(edits: list[dict]) -> list[dict]:
            return [
                {"path": ep, "content": (config.WORK_DIR / ep).read_text(encoding="utf-8")}
                for ep in {e["path"] for e in edits}
                if (config.WORK_DIR / ep).exists()
            ]

        current_files = merge_files(current_files, raw_new_files + _refresh_edits(split_edits))

        # ── Syntax validation + cycle tools + fix loop ───────────────────────
        # Track all .py paths written this cycle; grows if the fix loop adds more.
        validated_py: list[str] = (
            [f["path"] for f in raw_new_files if f["path"].endswith(".py")]
            + [e["path"] for e in split_edits if e["path"].endswith(".py")]
        )
        cycle_tool_results: list[dict] = []

        def _collect_failures() -> list[dict]:
            nonlocal cycle_tool_results
            syntax = check_python_syntax(validated_py, config.WORK_DIR)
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
            log.info(
                "Failures (%d) — fix attempt %d/%d: %s",
                len(failures), attempt, config.MAX_TOOL_FIX_ATTEMPTS,
                [f["name"] for f in failures],
            )
            fix = apply_tool_fixes(task, failures)
            fix_new = filter_gitignored(fix.get("new_files", []))
            fix_edits = split_large_edits(fix.get("edits", []), config.WORK_DIR, config.MAX_EDIT_SEARCH_LINES)
            write_files(fix_new)
            fix_failed = apply_edits(fix_edits, config.WORK_DIR)
            if fix_failed:
                corrected = retry_edits_with_llm(fix_failed, config.WORK_DIR)
                apply_edits(corrected, config.WORK_DIR)
            current_files = merge_files(current_files, fix_new + _refresh_edits(fix_edits))
            for fp in (
                [f["path"] for f in fix_new if f["path"].endswith(".py")]
                + [e["path"] for e in fix_edits if e["path"].endswith(".py")]
            ):
                if fp not in validated_py:
                    validated_py.append(fp)
            failures = _collect_failures()

        if failures:
            log.warning(
                "Still failing after %d fix attempt(s): %s",
                config.MAX_TOOL_FIX_ATTEMPTS, [f["name"] for f in failures],
            )
        # ─────────────────────────────────────────────────────────────────────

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
        reviews = run_all_reviews(
            diff, task, cycle,
            cfg={"branch": branch, "cycle_tool_results": cycle_tool_results},
        )

        from .storage import save_cycle
        total_score = save_cycle(task["id"], cycle, result, reviews, save_review_files=not use_gh)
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
        reviews = run_all_reviews(
            diff, task, cycle=1, cfg={"branch": branch, "cycle_tool_results": []},
        )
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
    Check for open lopr PRs from previous runs and prompt the user for each.

    - PRs with human comments  → offer to run a fix cycle addressing them.
    - PRs without comments     → offer to merge, skip, or exit.

    Returns True if the user chose to exit lopr.
    """
    if not github_configured() or not _is_interactive():
        return False

    log.info("Checking for open lopr PR(s) from previous runs...")
    open_prs = find_open_lopr_prs()
    if not open_prs:
        log.info("No open lopr PR(s) found.")
        return False

    # Fetch and count human comments for each PR upfront
    enriched = []
    for pr in open_prs:
        human = gh_fetch_human_comments(pr["number"])
        n = human.count("\n\n---\n\n") + 1 if human.strip() else 0
        enriched.append({**pr, "_human_comments": human, "_n_comments": n})

    width = 62
    print(f"\n{'=' * width}")
    print("OPEN LOPR PR(S) FROM PREVIOUS RUN(S)")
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
                    print(f"  Merge failed — left open.")

    print(f"\n{'─' * width}")
    return False


def build_arg_parser() -> argparse.ArgumentParser:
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
        "--pr-base", default=None,
        help="Branch that PRs target (default: same as --base-branch)",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name")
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
    parser.add_argument("--no-tools", action="store_true", help="Skip cycle tool execution")
    parser.add_argument("--no-resume", action="store_true", help="Skip checking for open PRs from previous runs")
    parser.add_argument("--no-detect", action="store_true", help="Skip project stack auto-detection")
    parser.add_argument("--no-plan", action="store_true", help="Skip planning pass before implementation")
    parser.add_argument("--no-gh", action="store_true", help="Skip gh calls")
    parser.add_argument("--no-git", action="store_true", help="Skip git operations")
    parser.add_argument("--plan-model", default=None, help="Ollama model for planning (default: same as --model)")
    parser.add_argument("--agent-tools", action="store_true", help="Enable ReAct tool-use loop for all phases")
    parser.add_argument("--agent-max-rounds", type=int, default=None, help=f"Max tool-use rounds per phase (default {config.AGENT_MAX_ROUNDS})")
    parser.add_argument("--allow-run-command", action="store_true", help="Allow LLM to run arbitrary shell commands via run_command tool")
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
    parser.add_argument("--task", help="Task to work on next", nargs='+')
    return parser


def main() -> None:
    handler = StatusAwareHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    signal.signal(signal.SIGINT, _sigint_handler)

    parser = build_arg_parser()
    args = parser.parse_args()

    config.WORK_DIR = Path(args.work_dir).resolve()
    config.REVIEWS_DIR = config.WORK_DIR / "reviews"

    cfg_search = [config.WORK_DIR]
    if args.tasks:
        cfg_search.insert(0, Path(args.tasks).parent.resolve())
    cfg = load_config_file(cfg_search)

    cmds = cfg.get("commands", {})
    tool_cfg = cfg.get("tools", {})
    gh_cfg = cfg.get("github", {})

    config.GIT_CMD = args.git_cmd or cmds.get("git", tool_cfg.get("git_cmd", "git"))
    config.GH_CMD = args.gh_cmd or cmds.get("gh", tool_cfg.get("gh_cmd", "gh"))
    config.GITHUB_OWNER = args.github_owner or gh_cfg.get("owner", "")
    config.GITHUB_REPO = args.github_repo or gh_cfg.get("repo", "")
    config.GITHUB_ISSUE_LABELS = args.issue_labels or gh_cfg.get("issue_labels", [])
    config.GITHUB_ISSUE_STATE = args.issue_state or gh_cfg.get("issue_state", "open")
    config.MODEL = args.model
    config.MAX_CYCLES = args.max_cycles
    config.THRESHOLD = args.threshold
    pr_base = args.pr_base or gh_cfg.get("pr_base") or None
    if not args.no_tools:
        config.CYCLE_TOOLS = cfg.get("cycle", {}).get("tools", [])

    # Auto-detect project stack (unless disabled)
    if not args.no_detect:
        try:
            config.PROJECT_PROFILE = detect_project(config.WORK_DIR)
            if not args.no_tools:
                detected_tools = config.PROJECT_PROFILE.as_cycle_tools()  # type: ignore[union-attr]
                if detected_tools:
                    explicit_names = {t["name"] for t in config.CYCLE_TOOLS}
                    extra = [t for t in detected_tools if t["name"] not in explicit_names]
                    if extra:
                        config.CYCLE_TOOLS = config.CYCLE_TOOLS + extra
                        log.info("Auto-detected %d cycle tool(s) added", len(extra))
        except Exception:
            log.warning("Project auto-detection failed", exc_info=True)

    config.PLAN_ENABLED = not args.no_plan
    config.GIT_ENABLED = not args.no_git
    config.GH_ENABLED = not args.no_gh
    config.PLAN_MODEL = args.plan_model or cfg.get("models", {}).get("plan", "")
    agent_cfg = cfg.get("agent", {})
    config.AGENT_TOOLS_ENABLED = args.agent_tools or agent_cfg.get("tools_enabled", False)
    if args.agent_max_rounds is not None:
        config.AGENT_MAX_ROUNDS = args.agent_max_rounds
    elif "max_rounds" in agent_cfg:
        config.AGENT_MAX_ROUNDS = int(agent_cfg["max_rounds"])
    config.AGENT_ALLOW_RUN_COMMAND = args.allow_run_command or agent_cfg.get("allow_run_command", False)

    using_github = args.tasks is None and not args.no_gh 

    log.info(
        "Config — model: %s | work-dir: %s | git: %s | gh: %s | threshold: %.1f/10.0 | max-cycles: %d"
        " | base-branch: %s | pr-base: %s",
        config.MODEL, config.WORK_DIR, config.GIT_CMD, config.GH_CMD,
        config.THRESHOLD, config.MAX_CYCLES,
        args.base_branch, pr_base or args.base_branch,
    )

    if not config.GITHUB_OWNER or not config.GITHUB_REPO:
        log.info("GitHub owner/repo not configured, auto-detecting from remote...")
        config.GITHUB_OWNER, config.GITHUB_REPO = detect_github_owner_repo(str(config.WORK_DIR))
        if not config.GITHUB_OWNER or not config.GITHUB_REPO:
            if using_github:
                log.error(
                    "Could not detect GitHub owner/repo. "
                    "Set in .orchestrator.toml or via --github-owner/--github-repo."
                )
                sys.exit(1)
        else:
            log.info("Auto-detected GitHub repo: %s/%s", config.GITHUB_OWNER, config.GITHUB_REPO)

    log.info("Starting Lopr Orchestrator...")
    log.info("Owner: %s, Repo: %s", config.GITHUB_OWNER, config.GITHUB_REPO)

    need_gh = using_github or github_configured()
    try:
        run_preflight_checks(need_gh=need_gh)
    except RuntimeError:
        sys.exit(1)

    if not args.no_check and not check_ollama():
        log.error("Start Ollama first:  ollama serve")
        sys.exit(1)

    ensure_git_repo()

    tasks_path: Path | None = None


    if args.task:
        tasks = [{
            "id": f"local__{i}",
            "title": t,
            "description": t
        } for i, t in enumerate(args.task)]

    elif args.tasks:
        tasks_path = Path(args.tasks)
        if not tasks_path.exists():
            log.error("Tasks file not found: %s", tasks_path)
            sys.exit(1)
        tasks: list[dict] = json.loads(tasks_path.read_text())
        for t in tasks:
            for field in ("id", "title", "description"):
                if field not in t:
                    log.error("Task missing required field '%s': %s", field, t)
                    sys.exit(1)
    else:
        tasks = fetch_github_issues(
            labels=config.GITHUB_ISSUE_LABELS or None,
            state=config.GITHUB_ISSUE_STATE,
        )
        if not tasks:
            log.error("No tasks found. Create GitHub issues or pass --tasks <file>.")
            sys.exit(1)
        # bugs first (label "bug"), then all others; each group by ascending issue number
        tasks.sort(key=lambda t: (
            0 if "bug" in t.get("tags", []) else 1,
            t.get("_github_issue_number", 0),
        ))

    config.PROJECT_CONTEXT = load_project_docs(
        tasks_path or config.WORK_DIR / "_none_", config.WORK_DIR
    )

    if args.only:
        tasks = [t for t in tasks if t["id"] in args.only]
        log.info("Running %d filtered task(s): %s", len(tasks), args.only)
    else:
        log.info("Running %d task(s)", len(tasks))

    # Check for open PRs from previous runs and let the user decide what to do
    if not args.no_resume:
        if resume_open_prs(args.base_branch):
            log.info("Exiting at user request.")
            sys.exit(0)

    results = []
    for i, task in enumerate(tasks, 1):
        log.info("\nTask %d/%d", i, len(tasks))
        try:
            summary = run_task(task, args.base_branch, pr_base)
            results.append(summary)
        except KeyboardInterrupt:
            log.warning("Interrupted — stopping after task %s", task["id"])
            results.append({
                "task_id": task["id"],
                "task_title": task["title"],
                "status": "interrupted",
                "good_to_go": False,
                "cycles_completed": 0,
                "final_score": None,
                "avg_scores_per_cycle": [],
            })
            break
        except Exception:
            log.exception("Task %s crashed", task["id"])
            results.append({
                "task_id": task["id"],
                "task_title": task["title"],
                "status": "error",
                "good_to_go": False,
                "cycles_completed": 0,
                "final_score": None,
                "avg_scores_per_cycle": [],
            })

    width = 62
    print(f"\n{'='*width}")
    print("LOPR RUN COMPLETE")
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

    config.REVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    run_out = {
        "timestamp": datetime.now(UTC).isoformat(),
        "tasks": results,
    }
    (config.REVIEWS_DIR / "run_summary.json").write_text(json.dumps(run_out, indent=2))


if __name__ == "__main__":
    main()
