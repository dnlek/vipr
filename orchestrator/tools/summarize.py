"""Compact summaries of cycle tool output for agent run_tests / run_linter tools."""

from __future__ import annotations

import re

from orchestrator.tools._constants import (
    AGENT_LINTER_ISSUES_TO_SHOW,
    AGENT_LINTER_MSG_CHARS,
    AGENT_TEST_FAILURES_TO_SHOW,
    AGENT_TEST_MSG_CHARS,
    LINTER_COMPACT_LINE_MAX,
    LINTER_COMPACT_MAX_ISSUES,
)


def _combined_run_output(r: dict) -> str:
    parts = []
    if r.get("stdout"):
        parts.append(r["stdout"])
    if r.get("stderr"):
        parts.append(r["stderr"])
    return "\n".join(parts)


def _truncate_msg(msg: str, max_len: int) -> str:
    one = " ".join(msg.split())
    if len(one) <= max_len:
        return one
    return one[: max_len - 3] + "..."


def _first_py_trace_line(
    text: str, start_idx: int, window: int = 2000
) -> tuple[str | None, str | None]:
    """First `path.py:lineno:` style line after a failure (pytest traceback)."""
    chunk = text[start_idx : start_idx + window]
    m = re.search(
        r"^([^\s<>\"']+\.(?:py|pyi|pyx)):(\d+):",
        chunk,
        re.MULTILINE,
    )
    if m:
        return m.group(1), m.group(2)
    return None, None


def parse_test_failures(text: str) -> tuple[list[str], int]:
    """
    Parse test output into short human-readable failure lines and a total count.

    Recognises pytest short-summary (FAILED/ERROR), Jest (FAIL lines), and a
    small unittest hook. Falls back to one excerpt line if nothing matches.
    """
    entries: list[str] = []
    seen_loc: set[str] = set()

    for m in re.finditer(r"^(FAILED|ERROR)\s+(\S+)\s*-\s*(.+)$", text, re.MULTILINE):
        loc = m.group(2).strip()
        msg = _truncate_msg(m.group(3).strip(), AGENT_TEST_MSG_CHARS)
        if loc in seen_loc:
            continue
        seen_loc.add(loc)
        _, lineno = _first_py_trace_line(text, m.end())
        if lineno and (loc.endswith(".py") or "::" in loc):
            disp = f"{loc}:{lineno} ({msg})"
        else:
            disp = f"{loc} ({msg})"
        entries.append(disp)

    total_py = len(re.findall(r"^FAILED\s+\S+", text, re.MULTILINE)) + len(
        re.findall(r"^ERROR\s+\S+", text, re.MULTILINE)
    )

    if not entries:
        for m in re.finditer(r"^FAIL\s+(\S+)\s*$", text, re.MULTILINE):
            path = m.group(1).strip()
            if path not in seen_loc:
                seen_loc.add(path)
                entries.append(f"{path} (see test output for details)")

    if not entries:
        for m in re.finditer(r"^(FAIL|ERROR):\s*(.+)$", text, re.MULTILINE):
            line = _truncate_msg(f"{m.group(1)}: {m.group(2)}", 120)
            key = line[:80]
            if key not in seen_loc:
                seen_loc.add(key)
                entries.append(line)

    if not entries:
        blob = " ".join(text.split())
        if blob:
            entries.append(_truncate_msg(blob, 160))
        return (entries, max(1, len(entries)))

    total = total_py if total_py > 0 else len(entries)
    return (entries, max(total, len(entries)))


def summarize_test_results(results: list[dict]) -> str:
    if not results:
        return "tests ok"
    if all(r.get("exit_code", -1) == 0 for r in results):
        return "tests ok"

    failing = [r for r in results if r.get("exit_code", -1) != 0]
    merged = "\n\n".join(
        f"--- {r['name']} (exit {r['exit_code']}) ---\n{_combined_run_output(r)}"
        for r in failing
    )

    hard_fail = [r for r in failing if r.get("exit_code") == -1]
    if hard_fail and not merged.strip():
        names = ", ".join(r["name"] for r in hard_fail)
        return f"Tests not ok. Tool(s) timed out or crashed: {names}."

    shown, total = parse_test_failures(merged)
    head = shown[:AGENT_TEST_FAILURES_TO_SHOW]
    rest = max(0, total - len(head))
    body = ", ".join(head)
    if rest > 0:
        body += f" and {rest} other test(s)"
    return f"Tests not ok. Failed {body}."


_RE_LINTER_DIAG = re.compile(
    r"^([^\s:]+\.(?:py|pyi|js|cjs|mjs|ts|tsx|jsx|vue|rs|go|java|kt|md)):(\d+)(?::(\d+))?:\s*(.+)$",
    re.MULTILINE,
)
_RE_RUFF_RULE = re.compile(r"^([A-Z]+\d+)(?:\s+\[\*\])?\s+(.+)$")
_RE_RUFF_ARROW = re.compile(r"^\s*-->\s+(.+?):(\d+):(\d+)\s*$")
_RE_RUFF_HELP = re.compile(r"^help:\s*(.+)$", re.IGNORECASE)


def extract_ruff_pretty_issue_lines(
    text: str,
    *,
    max_issues: int = LINTER_COMPACT_MAX_ISSUES,
    line_max: int = LINTER_COMPACT_LINE_MAX,
) -> tuple[list[str], int]:
    """
    Parse Ruff's multi-line (pretty) diagnostics into one line each:
    ``path:line CODE message | help`` when ``help:`` is present.
    """
    lines = text.splitlines()
    arrows: list[tuple[int, str, str, str]] = []
    for i, ln in enumerate(lines):
        m = _RE_RUFF_ARROW.match(ln)
        if m:
            arrows.append((i, m.group(1).strip(), m.group(2), m.group(3)))

    if not arrows:
        return [], 0

    out: list[str] = []
    total = len(arrows)
    for idx, (i, path, line, _col) in enumerate(arrows):
        if len(out) >= max_issues:
            break
        code, msg = "?", ""
        for j in range(i - 1, max(-1, i - 15), -1):
            if j < 0:
                break
            stripped = lines[j].strip()
            if not stripped or stripped.startswith("|") or stripped.startswith("-"):
                continue
            rm = _RE_RUFF_RULE.match(stripped)
            if rm:
                code, msg = rm.group(1), rm.group(2).strip()
                break
        help_txt = ""
        block_end = arrows[idx + 1][0] if idx + 1 < len(arrows) else len(lines)
        for j in range(i + 1, min(block_end, i + 40)):
            hm = _RE_RUFF_HELP.match(lines[j].strip())
            if hm:
                help_txt = hm.group(1).strip()
                break
        combined = f"{msg} | {help_txt}" if help_txt else msg
        combined = " ".join(combined.split())
        # One physical line, Ruff one-line shape so parse_linter_issues still works if re-parsed
        one = f"{path}:{line}:{_col}: {code} {combined}"
        one = _truncate_msg(one, line_max)
        out.append(one)

    return out, total


def compact_linter_stdout(stdout: str, tool_name: str = "", tool_type: str = "") -> str:
    """
    Replace verbose Ruff-style stdout with one-line-per-issue text for logs and LLM context.
    Non-lint tools and unrecognized formats are returned unchanged.
    """
    is_lint = (tool_type or "").lower() == "lint" or "lint" in (tool_name or "").lower()
    if not is_lint or not (stdout or "").strip():
        return stdout
    compact, total = extract_ruff_pretty_issue_lines(stdout)
    if not compact:
        return stdout
    extra = total - len(compact)
    body = "\n".join(compact)
    if extra > 0:
        body += f"\n… and {extra} more issue(s) (output compacted; run ruff locally for full text)"
    return body


def parse_linter_issues(text: str) -> tuple[list[str], int]:
    pretty, total_pretty = extract_ruff_pretty_issue_lines(
        text,
        max_issues=500,
        line_max=AGENT_LINTER_MSG_CHARS + 80,
    )
    if total_pretty > 0:
        shown = pretty[:AGENT_LINTER_ISSUES_TO_SHOW]
        return (shown, total_pretty)

    raw: list[tuple[str, str, str]] = []
    for m in _RE_LINTER_DIAG.finditer(text):
        path, line, _col, rest = m.group(1), m.group(2), m.group(3), m.group(4)
        rest = rest.strip()
        msg = _truncate_msg(rest, AGENT_LINTER_MSG_CHARS)
        raw.append((path, line, msg))

    if not raw:
        current = ""
        for ln in text.splitlines():
            fm = re.match(r"^(/[^\s:]+\.(?:js|ts|tsx|jsx|cjs|mjs))\s*$", ln.strip())
            if fm:
                current = fm.group(1)
                continue
            em = re.match(r"^\s*(\d+):(\d+)\s+(error|warning)\s+(.+)$", ln)
            if em and current:
                msg = _truncate_msg(em.group(4).strip(), AGENT_LINTER_MSG_CHARS)
                raw.append((current, em.group(1), msg))

    if not raw:
        return ([], 0)

    lines_out = [f"{p}:{ln} → {msg}" for p, ln, msg in raw[:AGENT_LINTER_ISSUES_TO_SHOW]]
    total = len(raw)
    return (lines_out, total)


def summarize_linter_results(results: list[dict]) -> str:
    if not results:
        return "linter ok"
    if all(r.get("exit_code", -1) == 0 for r in results):
        return "linter ok"

    failing = [r for r in results if r.get("exit_code", -1) != 0]
    merged = "\n\n".join(
        f"--- {r['name']} (exit {r['exit_code']}) ---\n{_combined_run_output(r)}"
        for r in failing
    )

    lines, total = parse_linter_issues(merged)
    if total == 0:
        excerpt = _truncate_msg(merged.replace("\n", " "), 220)
        return f"Linter not ok (no structured diagnostics). Excerpt: {excerpt}"

    shown = len(lines)
    if total <= shown:
        return f"Linter not ok. {total} issue(s):\n" + "\n".join(lines)
    more = total - shown
    return (
        f"Linter not ok. {total} issue(s), showing {shown} (top {shown}; {more} more):\n"
        + "\n".join(lines)
    )
