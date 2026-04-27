import os
import re
import json
import subprocess
import concurrent.futures
from pathlib import Path
from typing import Optional

# ... (imports and constants from original file) ...
DEFAULT_MODEL = "qwen3.6:35b-a3b-q8_0"
DEFAULT_MAX_CYCLES = 3
DEFAULT_THRESHOLD = 3.0  # mean per-reviewer score ≤ this → approved (lower = better)

PERSPECTIVES: list[dict[str, str]] = [
    {
        "name": "security",
        "role": "Security Engineer",
        "focus": (
            "vulnerabilities, authentication/authorization flaws, injection risks, "
            "OWASP Top 10, secrets exposure, insecure deserialization, SSRF"
        ),
    },
    {
        "name": "architecture",
        "role": "Software Architect",
        "focus": (
            "SOLID principles, coupling/cohesion, design patterns, separation of concerns, "
            "scalability, extensibility, dependency management"
        ),
    },
    {
        "name": "code_quality",
        "role": "Senior Developer",
        "focus": (
            "code smells, naming clarity, cyclomatic complexity, duplication, "
            "readability, dead code, over-engineering"
        ),
    },
    {
        "name": "qa",
        "role": "QA Engineer",
        "focus": (
            "test coverage, edge cases, error handling, input validation, "
            "test quality, missing assertions, flakiness risks"
        ),
    },
    {
        "name": "design",
        "role": "API/UX Designer",
        "focus": (
            "API ergonomics, interface clarity, consistency, developer experience, "
            "documentation completeness, backward compatibility"
        ),
    },
    {
        "name": "generic",
        "role": "Technical Reviewer",
        "focus": (
            "overall change quality, correctness, completeness, whether the change "
        ),
    },
]

# ... (other constants and helper functions) ...

def run_tools(tools: list[dict], work_dir: Path, branch: str, task_id: str, timeout: int = 60) -> list[dict]:
    """Run tool commands in parallel and return results."""
    results = []

    def run_tool(tool_cfg: dict) -> dict:
        cmd = tool_cfg["command"]
        cmd = cmd.replace("{work_dir}", str(work_dir))
        cmd = cmd.replace("{branch}", branch)
        cmd = cmd.replace("{task_id}", task_id)
        try:
            res = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=timeout, cwd=work_dir
            )
            stdout = res.stdout
            stderr = res.stderr
            exit_code = res.returncode
        except subprocess.TimeoutExpired:
            stdout = ""
            stderr = "Tool timed out"
            exit_code = -1

        # Truncate output to ~4000 chars
        max_len = 4000
        if len(stdout) > max_len:
            stdout = stdout[:2000] + "\n... [truncated] ...\n" + stdout[-2000:]
        if len(stderr) > max_len:
            stderr = stderr[:2000] + "\n... [truncated] ...\n" + stderr[-2000:]

        return {
            "name": tool_cfg["name"],
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
            "status": "pass" if exit_code == 0 else "finding",
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(tools)) as executor:
        futures = {executor.submit(run_tool, t): t for t in tools}
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())

    return results


def run_review(diff: str, task: dict, perspective: dict, cycle: int, branch: str) -> dict:
    system = REVIEW_SYSTEM.format(role=perspective["role"], name=perspective["name"])
    sep = "─" * 60
    doc_ctx = doc_retrieve(f"{perspective['focus']}\n{task['title']}")
    arch_note = (
        f"PROJECT ARCHITECTURE (verify the diff conforms to this):\n{doc_ctx}\n\n{sep}\n\n"
        if doc_ctx
        else ""
    )

    # Run tools if configured
    tools = perspective.get("tools", [])
    tool_results = []
    if tools:
        tool_results = run_tools(tools, WORK_DIR, branch, task["id"], timeout=60)

    tool_output_str = ""
    if tool_results:
        tool_output_str = "\n\nTOOL RESULTS:\n"
        for tr in tool_results:
            tool_output_str += f"\n### {tr['name']} ({tr['status']})\n"
            if tr['stdout']:
                tool_output_str += f"```stdout\n{tr['stdout']}\n```\n"
            if tr['stderr']:
                tool_output_str += f"```stderr\n{tr['stderr']}\n```\n"

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": (
            f"{arch_note}"
            f"You are reviewing as: {perspective['role']}\n"
            f"Your focus area: {perspective['focus']}\n\n"
            f"Task being implemented: {task['title']}\n"
            f"{task.get('description', '')}\n\n"
            f"Full diff (cycle {cycle}):\n{diff[:14000]}"
            f"{tool_output_str}"
        )},
    ]

    ctx_parts = [
        f"task.title [{len(task['title'])}]",
        f"task.description [{len(task.get('description', ''))}]",
        f"diff [{min(len(diff), 14000)}]",
    ]
    if doc_ctx:
        ctx_parts.append(f"architecture [{len(doc_ctx)}]")
    if tool_results:
        ctx_parts.append(f"tools [{len(tool_results)}]")
    log.info("  [%s] Context: %s", perspective["name"], ", ".join(ctx_parts))

    raw = ollama_chat(messages, temperature=0.3, max_tokens=2048)
    _log_thinking(raw, tag=perspective["name"])
    result = extract_json(raw or "")

    if result is None and raw and raw.strip():
        snippet = re.sub(r"", "", raw).strip()[:300].replace("\n", " ")
        log.warning("Review [%s] did not parse as JSON — retrying\n  snippet: %r", perspective["name"], snippet)
        retry_messages = [
            *messages,
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Reply with ONLY the JSON object. Start with { end with }."},
        ]
        raw2 = ollama_chat(retry_messages, temperature=0.0, max_tokens=2048)
        _log_thinking(raw2, tag=perspective["name"])
        result = extract_json(raw2 or "")

        if result is None:
            # Model returned real prose both times — salvage what we can
            best_raw = raw2 if (raw2 and raw2.strip()) else raw
            snippet2 = re.sub(r"", "", best_raw).strip()[:300].replace("\n", " ")
            log.warning("Review [%s] parse failed after retry — extracting from plain text\n  snippet: %r", perspective["name"], snippet2)
            result = _parse_plain_review(best_raw, perspective)

    if not result:
        log.warning("Review [%s] — empty response, recording as no findings", perspective["name"])
        result = {
            "perspective": perspective["name"],
            "score": 0,
            "action_items": [],
            "verdict": "approve",
            "summary": "empty response — no findings recorded",
        }

    result["role"] = perspective["role"]
    result["tool_results"] = tool_results  # Attach tool results for PR comment
    return result


def run_all_reviews(diff: str, task: dict, cycle: int, branch: str) -> list[dict]:
    perspectives = classify_diff(diff)
    if len(perspectives) <= 1:
        # No benefit to threading a single reviewer
        r = run_review(diff, task, perspectives[0], cycle, branch)
        log.info("  [%s] score=%s/10  verdict=%s", perspectives[0]["name"], r.get("score"), r.get("verdict"))
        return [r]

    log.info("Running %d reviewers in parallel...", len(perspectives))
    reviews: list[dict] = [{}] * len(perspectives)
    with ThreadPoolExecutor(max_workers=len(perspectives)) as executor:
        future_to_idx = {
            executor.submit(run_review, diff, task, p, cycle, branch): (i, p)
            for i, p in enumerate(perspectives)
        }
        for future in as_completed(future_to_idx):
            i, p = future_to_idx[future]
            r = future.result()
            log.info("  [%s] score=%s/10  verdict=%s", p["name"], r.get("score"), r.get("verdict"))
            reviews[i] = r
    return reviews


def format_review_comment(review: dict, cycle: int, tool_results: Optional[list[dict]] = None) -> str:
    # ... (existing formatting logic) ...
    verdict_icon = {
        "approve": "✅",
        "request_changes": "🔄",
        "comment": "💬",
    }.get(review.get("verdict"), "❓")

    lines = [
        f"## {verdict_icon} {review.get('perspective', 'Reviewer')} Review (Cycle {cycle})",
        f"**Score:** {review.get('score', 'N/A')}/10",
        f"**Verdict:** {review.get('verdict', 'N/A')}",
        f"**Summary:** {review.get('summary', 'No summary provided')}",
    ]

    action_items = review.get("action_items", [])
    if action_items:
        lines.append("\n### Action Items")
        for item in action_items:
            if isinstance(item, dict):
                file = item.get("file", "unknown")
                line = item.get("line", "")
                problem = item.get("problem", "")
                fix = item.get("fix", "")
                loc = f"{file}:{line}" if line else file
                lines.append(f"- **{loc}**: {problem}")
                if fix:
                    lines.append(f"  - **Fix**: {fix}")
            else:
                lines.append(f"- {item}")

    # Legacy compatibility
    issues = review.get("issues", [])
    suggestions = review.get("suggestions", [])
    if issues:
        lines.append("\n### Issues")
        for issue in issues:
            lines.append(f"- {issue}")
    if suggestions:
        lines.append("\n### Suggestions")
        for suggestion in suggestions:
            lines.append(f"- {suggestion}")

    # Tool output block
    if tool_results:
        lines.append("\n<details>")
        lines.append("<summary>Tool Output</summary>")
        lines.append("")
        for tr in tool_results:
            lines.append(f"### {tr['name']} ({tr['status']})")
            lines.append("")
            if tr['stdout']:
                lines.append(f"```stdout")
                lines.append(tr['stdout'])
                lines.append("```")
                lines.append("")
            if tr['stderr']:
                lines.append(f"```stderr")
                lines.append(tr['stderr'])
                lines.append("```")
                lines.append("")
        lines.append("</details>")

    return "\n".join(lines)

# ... (rest of the file) ...
