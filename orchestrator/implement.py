import logging
from collections import Counter

from . import config
from . import progress as _prog
from .llm import ollama_chat_json
from .llm_roles import REASONING_HINT, prompt_variant, resolve_effective_llm
from .planner import is_answer_question_intent, plan_task
from .repo_map import build_repo_map
from .vipr_state import fetch_context_chunk_snippets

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
  "new_files" overwrites for existing modules are wrong for renames/refactors and will break \
the tree.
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
    {"path": "relative/path/existing.py", "search": "<exact verbatim text>", \
"replace": "<replacement>"}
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
    if prompt_variant(resolve_effective_llm("implement", None)[1]) == "reasoning":
        impl_system += "\n\n" + REASONING_HINT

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
        parts = [f"{p}\u00d7{n}" for p, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:24]]
        etail = f" …({len(c) - 24} more paths)" if len(c) > 24 else ""
        log.info(
            "  implement edits: %d block(s) over %d path(s) — %s%s",
            len(_ed),
            len(c),
            ", ".join(parts),
            etail,
        )
    return result
