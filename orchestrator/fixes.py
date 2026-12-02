import logging

from . import config
from .llm import ollama_chat_json
from .repo_map import build_repo_map

log = logging.getLogger(__name__)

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
    {"path": "relative/path/existing.py", "search": "<exact verbatim text>", \
"replace": "<replacement>"}
  ],
  "summary": "one-line description of what changed",
  "addressed": ["one-sentence description per fix"],
  "deferred": ["one-sentence reason per deferred item"]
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
        syn = next((r["synthesis"] for r in reviews if r.get("synthesis")), None)
        if syn:  # [review] synthesize: one ranked list replaces the raw reviews
            n_requesting = 1
            review_text = "\n## Synthesized review (ranked, most important first)\n"
            for item in syn.get("action_items", []):
                if not isinstance(item, dict):
                    item = {"problem": item}
                review_text += f"  Issue: {item.get('problem', '')}\n"
                if item.get("fix"):
                    review_text += f"  Fix: {item['fix']}\n"
            for t in syn.get("tradeoffs", []):
                review_text += f"  Trade-off (use judgement): {t}\n"
        for r in [] if syn else reviews:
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
        "PROJECT ARCHITECTURE AND CONSTRAINTS (follow strictly):\n"
        f"{config.PROJECT_CONTEXT}\n\n{sep}\n\n"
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
    {"path": "relative/path/existing.py", "search": "<exact verbatim text>", \
"replace": "<replacement>"}
  ],
  "summary": "one-line description of what was fixed"
}"""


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
        "  tool-fix context: %d failing tool(s) | %d file(s) in prompt "
        "(%d named in output) | total≈%dtok",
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
