"""Compact summaries of cycle tool output for agent run_tests / run_linter tools."""

from __future__ import annotations

import re

from orchestrator.tools._constants import (
    AGENT_LINTER_ISSUES_TO_SHOW,
    AGENT_LINTER_MSG_CHARS,
    AGENT_TEST_FAILURES_TO_SHOW,
    AGENT_TEST_MSG_CHARS,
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


def parse_linter_issues(text: str) -> tuple[list[str], int]:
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
