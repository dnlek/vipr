import json
import logging
import os
import signal
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from vipr.config import OrchestratorCliConfig

from . import config
from . import progress as _prog
from .autodetect import detect_project
from .config import load_config_file
from .editor import apply_edits, retry_edits_with_llm, split_large_edits
from .executor import (
    _run,
    commit_all,
    create_task_branch,
    ensure_git_repo,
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
from .llm import check_llm, load_project_docs, ollama_chat_json
from .planner import is_answer_question_intent, plan_task
from .progress import StatusAwareHandler
from .repo_map import build_repo_map
from .reviewer import run_all_reviews
from .syntax_check import SOURCE_SYNTAX_SUFFIXES, check_syntax
from .vipr_state import fetch_context_chunk_snippets, sync_vipr_file_index

log = logging.getLogger(__name__)

IMPL_SYSTEM = """\
You are an expert software engineer. Implement the task completely and correctly.
Be concise: no explanations, no comments in code unless essential, no filler text.

Task priority:
- Deliver what the user asked for first (renames, refactors, features). Use search_repo, the
  repo_map tool, or the path list to find every occurrence if the task is project-wide (e.g.
  rename a string or identifier everywhere it must change). When the planner lists
  context_chunks with ``path`` + ``chunk_index``, use the **get_chunk_text** tool to load those
  slices from the vipr index before editing.
- Do not spend the cycle on unrelated style or lint preferences unless the task explicitly says so.

Output rules:
- The prompt does NOT include full file bodies. Read and search code with your tools (repo_map,
  get_chunk_text, get_code, get_lines, search_file, search_repo, move_path) before proposing edits;
  copy verbatim
  search strings from tool output. Use repo_map for a ranked list of Python paths (import
  frequency); pass keyword to prioritize paths and files containing that substring. Use move_path
  only for renames/moves inside the repo (both paths repo-relative).
- If a path already exists in the repo (or appears in the file list / repo_map output), you MUST use
  "edits" with search/replace blocks — never put that path under "new_files". Full-file
  "new_files" overwrites for existing modules are wrong for renames/refactors and will break the tree.
- For renames (packages, dirs, imports, strings): use many small "edits" across the right files;
  do not invent a replacement implementation of an unrelated module.
- On the final turn, respond with ONLY the JSON object — no preamble, no markdown fences, no
  prose before or after the JSON.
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

ASK_SYSTEM = """\
You are an expert software engineer answering questions about this repository.
Be accurate: use tools to read and search the codebase before concluding. If the repo does not
contain enough evidence, say so briefly instead of guessing.

This mode is read-only — you do not edit files, run tests, or run shell commands.

Output rules:
- Use repo_map, get_chunk_text, get_code, get_function, get_lines, search_file, and search_repo
  as needed. Prefer citing what you actually saw in tool output.
- On the final turn, respond with ONLY a JSON object — no preamble, no markdown fences wrapping
  the whole reply, no prose before or after the JSON.

Return ONLY a valid JSON object:
{
  "answer": "<direct answer to the question; plain text or light markdown inside this string>",
  "sources": [
    {"path": "relative/path.py", "note": "optional short note"}
  ]
}

"sources" may be omitted or an empty list if nothing specific was needed."""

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
The tool output below is ground truth.

Scope (critical):
- For linter output: fix ONLY issues in files listed under paths edited this cycle. Never edit
  other files for lint/style unless the user task explicitly asks for repo-wide lint cleanup.
- Fix ONLY violations shown in the tool output for the files whose full content was included.
- If the user task (see Task title) is unfinished (e.g. a rename), complete that task in the SAME
  files you touch for the errors — do not ignore the task to chase style-only churn elsewhere.
- Prefer the smallest edit that resolves each reported issue. Do not reformat or restyle code
  that has no reported problem on those lines.
- Do not convert f-strings to %-formatting (or the reverse) unless the linter output explicitly
  flags that exact line and rule.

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


def _prioritize_paths_for_tool_fix(
    mentioned: set[str],
    touched_py: list[str] | None,
    *,
    overflow_cap: int = 12,
    no_touch_cap: int = 20,
) -> list[str]:
    """Prefer paths touched this cycle so lint-fix does not load the whole repo."""
    if not mentioned:
        return []
    touched_list = list(touched_py or [])
    seen: set[str] = set()
    priority: list[str] = []
    for p in touched_list:
        if p in mentioned and p not in seen:
            priority.append(p)
            seen.add(p)
    rest = sorted(p for p in mentioned if p not in seen)
    if priority:
        return priority + rest[:overflow_cap]
    return rest[:no_touch_cap]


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


def _implement_via_planner_ask(task: dict, plan: dict) -> dict:
    """Planner classified the task as Q&A — run ask-style completion, no repo edits."""
    from .agent_loop import run_agent_loop
    from .tools import ASK_TOOLS, build_tools_prompt

    log.info(
        "Planner intent is Q&A (%r) — switching to ask flow (no code edits)",
        plan.get("intent"),
    )
    embedded_repo_map = "" if config.AGENT_TOOLS_ENABLED else build_repo_map(config.WORK_DIR)

    user_msg = f"Question: {task['title']}\n\n{task.get('description', '')}"
    user_msg += (
        "\n\n--- Planner ---\n"
        f"The planner classified this as informational only (intent: {plan.get('intent')}). "
        "Answer from the repository; do not propose file edits or new files."
    )
    if plan.get("summary"):
        user_msg += f"\n\nPlanner summary: {plan['summary']}"
    targets = plan.get("targets") or []
    if targets:
        user_msg += "\n\nPaths the planner suggests inspecting (read/search only; no edits):"
        for t in targets[:24]:
            if not isinstance(t, dict) or not t.get("path"):
                continue
            user_msg += f"\n- {t.get('path')}"
            for line in (t.get("instructions") or [])[:4]:
                user_msg += f"\n    • {line}"
    ctx_specs = [
        c
        for c in (plan.get("context_chunks") or [])
        if isinstance(c, dict) and c.get("path")
    ]
    if ctx_specs:
        snippets = fetch_context_chunk_snippets(config.WORK_DIR, ctx_specs)
        user_msg += "\n\n--- Planner context chunks ---"
        for sn in snippets:
            p = sn.get("path", "")
            ci = sn.get("chunk_index", 0)
            if sn.get("error"):
                user_msg += f"\n\n### {p} [chunk_index={ci}]\n(error: {sn['error']})"
            else:
                meta = []
                if sn.get("chunk_type"):
                    meta.append(f"type={sn['chunk_type']}")
                if sn.get("ast_node_name"):
                    meta.append(f"name={sn['ast_node_name']}")
                head = f"### {p} [chunk_index={ci}"
                if meta:
                    head += ", " + ", ".join(meta)
                head += "]\n"
                user_msg += "\n\n" + head + (sn.get("text") or "")
    if config.PROJECT_PROFILE is not None:
        profile_ctx = config.PROJECT_PROFILE.as_context_str()  # type: ignore[union-attr]
        if profile_ctx:
            user_msg += f"\n\n{profile_ctx}"
    if embedded_repo_map:
        user_msg += f"\n\n{embedded_repo_map}"
    elif config.AGENT_TOOLS_ENABLED:
        user_msg += (
            "\n\nRanked Python paths are not inlined here. Call the repo_map tool if you "
            'need an overview (optional args: {"keyword": "substring"}).'
        )
    if not config.AGENT_TOOLS_ENABLED:
        user_msg += (
            "\n\nNote: Agent file tools are disabled — use the planner summary, path hints, "
            "and any embedded repo map above only."
        )
    if config.PROJECT_CONTEXT:
        user_msg = (
            "PROJECT ARCHITECTURE AND CONSTRAINTS (read carefully):\n"
            f"{config.PROJECT_CONTEXT}\n\n{'─'*60}\n\n{user_msg}"
        )

    if config.AGENT_TOOLS_ENABLED:
        ask_system = (
            ASK_SYSTEM
            + "\n\nUse tools to inspect the repository before answering.\n\n"
            + build_tools_prompt(ASK_TOOLS)
        )
        messages = [
            {"role": "system", "content": ask_system},
            {"role": "user", "content": user_msg},
        ]
        raw = run_agent_loop(
            messages,
            work_dir=config.WORK_DIR,
            branch=f"task/{task['id']}",
            task_id=task["id"],
            tag="ask",
            role="ask",
        )
    else:
        ask_system = ASK_SYSTEM + (
            "\n\nNo file-read tools — answer from the planner summary, path hints, "
            "embedded repo map, and project context only."
        )
        messages = [
            {"role": "system", "content": ask_system},
            {"role": "user", "content": user_msg},
        ]
        raw = ollama_chat_json(messages, temperature=0.1, tag="ask", role="ask")

    if not raw or not isinstance(raw, dict):
        log.error("Planner Q&A flow: no parseable JSON result")
        return {"new_files": [], "edits": [], "summary": "ask parse error", "notes": ""}

    answer = raw.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        log.error('Planner Q&A flow: missing or empty "answer" in JSON')
        return {"new_files": [], "edits": [], "summary": "ask missing answer", "notes": ""}

    print(answer)
    _prog.phase_detail("Planner Q&A: answer printed to stdout")

    a = answer.strip()
    summary_store = a[:500] + ("…" if len(a) > 500 else "")
    return {
        "new_files": [],
        "edits": [],
        "summary": summary_store,
        "notes": "planner intent: answer_question",
        "ask_completed": True,
    }


def implement(task: dict) -> dict:
    log.info("Implementing: %s", task["title"])
    embedded_repo_map = "" if config.AGENT_TOOLS_ENABLED else build_repo_map(config.WORK_DIR)

    # Planning pass: identifies which files to touch and the approach.
    # The plan's file list drives targeted file content loading, keeping context small.
    plan = plan_task(task, embedded_repo_map)
    if is_answer_question_intent(plan.get("intent")):
        return _implement_via_planner_ask(task, plan)

    # Paths to focus (no full bodies — implement uses tools to read files).
    explicit = list(dict.fromkeys(fp for fp in (task.get("files") or []) if fp))
    target_paths: list[str] = []
    for t in plan.get("targets") or []:
        if isinstance(t, dict) and t.get("path"):
            target_paths.append(str(t["path"]).replace("\\", "/").strip().lstrip("./"))
    target_paths = list(dict.fromkeys(target_paths))
    ctx_paths: list[str] = []
    for c in plan.get("context_chunks") or []:
        if isinstance(c, dict) and c.get("path"):
            ctx_paths.append(str(c["path"]).replace("\\", "/").strip().lstrip("./"))
    ctx_paths = list(dict.fromkeys(ctx_paths))
    merged_paths = explicit + [p for p in target_paths if p not in set(explicit)]
    merged_paths += [p for p in ctx_paths if p not in set(merged_paths)]
    files_to_load = merged_paths

    file_hints: list[str] = []
    seen_hints: set[str] = set()
    for seq in (target_paths, ctx_paths, explicit):
        for p in seq:
            if p not in seen_hints:
                seen_hints.add(p)
                file_hints.append(p)
            if len(file_hints) >= 3:
                break
        if len(file_hints) >= 3:
            break

    path_lines: list[str] = []
    for fp in files_to_load:
        exists = (config.WORK_DIR / fp).exists()
        suffix = "" if exists else "  (not on disk yet — create if needed)"
        path_lines.append(f"  - {fp}{suffix}")

    paths_section = ""
    if path_lines:
        paths_section = (
            "\n\nPlanner / task paths to consider (read contents with repo_map, get_code, "
            "get_lines, search_file, search_repo, or move_path — "
            "file bodies are NOT inlined here):\n"
            + "\n".join(path_lines[:200])
            + ("\n  … (paths truncated)" if len(path_lines) > 200 else "")
        )

    user_msg = f"Task: {task['title']}\n\n{task['description']}"
    if file_hints:
        joined = ", ".join(file_hints)
        log.info("Planner file hints (top 3): %s", joined)
        user_msg += f"\n\nTop file hints: {joined}"
    if plan.get("intent"):
        user_msg += f"\n\nPlanner intent: {plan['intent']}"
    if plan.get("summary"):
        user_msg += f"\nPlanner summary: {plan['summary']}"
    targets = plan.get("targets") or []
    if targets:
        user_msg += "\n\nPlanner targets (do in a sensible order; instructions are per file):"
        for i, t in enumerate(targets, start=1):
            if not isinstance(t, dict):
                continue
            p = str(t.get("path", "")).replace("\\", "/")
            act = str(t.get("action", "update"))
            user_msg += f"\n\n--- Target {i}: {p} ({act}) ---"
            for j, line in enumerate(t.get("instructions") or [], start=1):
                user_msg += f"\n  {j}. {line}"
    if paths_section:
        user_msg += paths_section
    ctx_specs = [
        c
        for c in (plan.get("context_chunks") or [])
        if isinstance(c, dict) and c.get("path")
    ]
    if ctx_specs:
        snippets = fetch_context_chunk_snippets(config.WORK_DIR, ctx_specs)
        user_msg += "\n\n--- Planner context chunks (indexed snippets) ---"
        for sn in snippets:
            p = sn.get("path", "")
            ci = sn.get("chunk_index", 0)
            if sn.get("error"):
                user_msg += f"\n\n### {p} [chunk_index={ci}]\n(error: {sn['error']})"
            else:
                meta = []
                if sn.get("chunk_type"):
                    meta.append(f"type={sn['chunk_type']}")
                if sn.get("ast_node_name"):
                    meta.append(f"name={sn['ast_node_name']}")
                head = f"### {p} [chunk_index={ci}"
                if meta:
                    head += ", " + ", ".join(meta)
                head += "]\n"
                user_msg += "\n\n" + head + (sn.get("text") or "")
    if config.PROJECT_PROFILE is not None:
        profile_ctx = config.PROJECT_PROFILE.as_context_str()  # type: ignore[union-attr]
        if profile_ctx:
            user_msg += f"\n\n{profile_ctx}"
    if embedded_repo_map:
        user_msg += f"\n\n{embedded_repo_map}"
    elif config.AGENT_TOOLS_ENABLED:
        user_msg += (
            "\n\nRanked Python paths are not inlined here. Call the repo_map tool first if you "
            'need an overview (optional args: {"keyword": "substring"} — matches in path or '
            "source rank first, then by hit count and inbound import frequency)."
        )
    if not config.AGENT_TOOLS_ENABLED:
        user_msg += (
            "\n\nNote: Agent file tools are disabled — full files are still not inlined. "
            "You only have the repo map and path list above; enable agent tools for reliable "
            "reads/edits."
        )
        log.warning(
            "implement: AGENT_TOOLS_ENABLED=false — no inlined bodies and no get_code/search tools"
        )
    if config.PROJECT_CONTEXT:
        user_msg = (
            f"PROJECT ARCHITECTURE AND CONSTRAINTS (read carefully and follow strictly):\n"
            f"{config.PROJECT_CONTEXT}\n\n{'─'*60}\n\n{user_msg}"
        )

    if config.AGENT_TOOLS_ENABLED:
        from .agent_loop import run_agent_loop
        from .tools import IMPLEMENT_TOOLS, build_tools_prompt
        impl_system = (
            IMPL_SYSTEM
            + "\n\nUse tools to fetch additional context before producing edits.\n\n"
            + build_tools_prompt(IMPLEMENT_TOOLS)
        )
    else:
        impl_system = IMPL_SYSTEM + (
            "\n\nNo file-read tools are available — you must rely on the repo map and path list "
            "only; keep edits minimal and well-scoped."
        )

    messages = [
        {"role": "system", "content": impl_system},
        {"role": "user", "content": user_msg},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info(
        "  context: repo_map=%dch | path_hints=%dch | proj_ctx=%dch | total≈%dtok | agent_tools=%s",
        len(embedded_repo_map),
        len(paths_section),
        len(config.PROJECT_CONTEXT),
        total_chars // 4,
        config.AGENT_TOOLS_ENABLED,
    )

    from . import progress as _prog

    rm_note = (
        f"repo map embedded ({len(embedded_repo_map):,} ch)"
        if embedded_repo_map
        else "repo map via repo_map tool (not embedded)"
    )
    _prog.phase_detail(
        f"Prompt: {rm_note}, {len(files_to_load)} path hint(s) "
        f"({len(paths_section):,} ch) — no full file bodies inlined"
    )
    if files_to_load:
        _prev = ", ".join(files_to_load[:30])
        if len(files_to_load) > 30:
            _prev += f", … +{len(files_to_load) - 30} more"
        _prog.phase_detail(f"Planner/task paths (use tools to read): {_prev}")
    if config.AGENT_TOOLS_ENABLED:
        _prog.phase_detail("Agent tools on — each tool call prints as ↳ during implement")
    else:
        _prog.phase_detail(
            "Agent tools off — one long model call; no tool lines until next cycle "
            "(thinking/preamble logged at INFO when the model returns)"
        )

    if config.AGENT_TOOLS_ENABLED:
        branch = f"task/{task['id']}"
        result = run_agent_loop(
            messages,
            work_dir=config.WORK_DIR,
            branch=branch,
            task_id=task["id"],
            tag="implement",
            role="implement",
        )
    else:
        result = ollama_chat_json(messages, tag="implement", role="implement")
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
    _nf = result.get("new_files") or []
    _ed = result.get("edits") or []
    if _nf:
        paths = [str(f.get("path", "")) for f in _nf if isinstance(f, dict)]
        tail = f" …(+{len(paths) - 24} more)" if len(paths) > 24 else ""
        log.info("  implement new_files paths: %s%s", ", ".join(paths[:24]), tail)
    if _ed:
        c = Counter(str(e.get("path", "")) for e in _ed if isinstance(e, dict) and e.get("path"))
        parts = [f"{p}×{n}" for p, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:24]]
        etail = f" …({len(c) - 24} more paths)" if len(c) > 24 else ""
        log.info(
            "  implement edits: %d block(s) over %d path(s) — %s%s",
            len(_ed),
            len(c),
            ", ".join(parts),
            etail,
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

    result = ollama_chat_json(messages, temperature=0.15, tag="fix", role="fix")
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


def apply_tool_fixes(
    task: dict,
    failures: list[dict],
    touched_py: list[str] | None = None,
) -> dict:
    log.info("Requesting tool-failure fixes for: %s", [f["name"] for f in failures])
    repo_map = build_repo_map(config.WORK_DIR)

    # Extract file paths mentioned in failure output and include their content
    import re as _re
    mentioned: set[str] = set()
    for f in failures:
        for text in (f.get("stdout", ""), f.get("stderr", "")):
            for m in _re.finditer(r"([\w./\\-]+\.py)(?::\d+)?", text):
                mentioned.add(m.group(1))

    ordered = _prioritize_paths_for_tool_fix(mentioned, touched_py)
    if len(ordered) < len(mentioned):
        log.info(
            "  tool-fix: file context %d → %d path(s) (touched-this-cycle first; cap spillover)",
            len(mentioned),
            len(ordered),
        )

    file_contexts = ""
    for fp in ordered:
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

    touched_block = ""
    if touched_py:
        head = "\n".join(f"  - {p}" for p in touched_py[:48])
        touched_block = (
            "Paths edited or syntax-checked this cycle — fix tool errors HERE first "
            "(do not roam the repo for unrelated cleanups):\n"
            f"{head}\n\n"
        )

    repo_map_block = f"{repo_map}\n\n" if repo_map else ""
    messages = [
        {"role": "system", "content": TOOL_FIX_SYSTEM},
        {"role": "user", "content": (
            f"{touched_block}"
            f"{repo_map_block}"
            f"Task: {task['title']}\n\n"
            f"Tool failures to fix (ground truth):\n{failures_text}"
            f"{file_contexts}"
        )},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info(
        "  tool-fix context: %d failing tool(s) | %d file(s) in prompt (%d named in output) | total≈%dtok",
        len(failures), len(ordered), len(mentioned), total_chars // 4,
    )

    result = ollama_chat_json(messages, temperature=0.1, tag="tool-fix", role="tool_fix")
    if not result:
        log.warning(
            "Tool fix response did not parse — no changes "
            "(see preceding [tool-fix] unparsed raw logs from the LLM layer)",
        )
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

        def _collect_failures() -> list[dict]:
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
            fix_edits = split_large_edits(fix.get("edits", []), config.WORK_DIR, config.MAX_EDIT_SEARCH_LINES)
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
        reviews = run_all_reviews(
            diff,
            task,
            cycle,
            cfg={
                "branch": branch,
                "cycle_tool_results": cycle_tool_results,
                "cycle_touched_py": validated_py,
            },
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
                    print("  Merge failed — left open.")

    print(f"\n{'─' * width}")
    return False


def run_orchestrator(cli_cfg: OrchestratorCliConfig) -> None:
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
    config.GIT_ENABLED = not cli_cfg.no_git
    config.GH_ENABLED = not cli_cfg.no_gh
    _plan_src = cli_cfg.plan_model or cfg.get("models", {}).get("plan", "") or ""
    config.PLAN_MODEL = str(_plan_src).strip() if _plan_src else ""
    config.PLAN_LLM_PROVIDER = ""
    _prov_plan, _name_plan = parse_prefixed_model(config.PLAN_MODEL)
    if _prov_plan:
        config.PLAN_MODEL = _name_plan
        config.PLAN_LLM_PROVIDER = _prov_plan

    config.EMBED_MODEL = cfg.get("models", {}).get("embed", config.EMBED_MODEL)

    apply_llm_config_section(
        cfg.get("llm") or {},
        env_provider=os.environ.get("LLM_PROVIDER", "").strip(),
    )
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
        tasks = [{
            "id": f"local__{i}",
            "title": t,
            "description": t
        } for i, t in enumerate(cli_cfg.inline_tasks)]

    elif cli_cfg.tasks:
        tasks_path = Path(cli_cfg.tasks)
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

    if cli_cfg.only:
        tasks = [t for t in tasks if t["id"] in cli_cfg.only]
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
    if not cli_cfg.no_resume:
        if resume_open_prs(cli_cfg.base_branch):
            log.info("Exiting at user request.")
            sys.exit(0)

    results = []
    for i, task in enumerate(tasks, 1):
        log.info("\nTask %d/%d", i, len(tasks))
        try:
            summary = run_task(task, cli_cfg.base_branch, pr_base)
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


def main(argv: list[str] | None = None) -> None:
    """Entry point for `python -m orchestrator` (delegates CLI parsing to `vipr.cli`)."""
    from vipr.cli import parse_orchestrator_args

    run_orchestrator(parse_orchestrator_args(argv))


if __name__ == "__main__":
    main()
