"""
Tool registry for agentic context fetching.

Each tool is a pure function that takes (args, work_dir, branch, task_id) and returns a string.
The registry maps names to descriptions and handlers for use in the ReAct loop.
"""
import ast
import logging
import re
import subprocess
from pathlib import Path

from . import config
from .executor import run_tools

log = logging.getLogger(__name__)

_MAX_FILE_CHARS = 8000
_MAX_SEARCH_RESULTS = 30
_MAX_CMD_CHARS = 3000

# Agent tool output: keep run_tests / run_linter feedback short for the LLM context
_AGENT_TEST_FAILURES_TO_SHOW = 2
_AGENT_LINTER_ISSUES_TO_SHOW = 10
_AGENT_TEST_MSG_CHARS = 100
_AGENT_LINTER_MSG_CHARS = 90

# Tool subsets exposed to each pipeline phase
PLAN_TOOLS = ["get_code", "get_function", "search_repo", "search_file"]
IMPLEMENT_TOOLS = [
    "get_code", "get_function", "get_lines",
    "search_file", "search_repo",
    "run_command", "run_tests", "run_linter",
]
REVIEW_TOOLS = ["get_code", "get_function", "get_lines", "search_file", "search_repo"]


# ── Handlers ──────────────────────────────────────────────────────────────────

def _tool_get_code(args: dict, work_dir: Path, **_) -> str:
    path = args.get("path", "")
    p = work_dir / path
    if not p.exists():
        return f"Error: file not found: {path}"
    content = p.read_text(encoding="utf-8", errors="replace")
    if len(content) > _MAX_FILE_CHARS:
        half = _MAX_FILE_CHARS // 2
        content = (
            content[:half]
            + f"\n... [truncated — {len(content)} total chars] ...\n"
            + content[-half:]
        )
    return content


def _tool_get_function(args: dict, work_dir: Path, **_) -> str:
    path = args.get("path", "")
    name = args.get("name", "")
    p = work_dir / path
    if not p.exists():
        return f"Error: file not found: {path}"
    try:
        source = p.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=path)
    except SyntaxError as e:
        return f"Error: cannot parse {path}: {e}"
    lines = source.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            start = node.lineno - 1
            end = node.end_lineno  # type: ignore[attr-defined]
            return "\n".join(lines[start:end])
    return f"Error: function or method '{name}' not found in {path}"


def _tool_get_lines(args: dict, work_dir: Path, **_) -> str:
    path = args.get("path", "")
    start = max(1, int(args.get("start", 1)))
    end = int(args.get("end", start))
    p = work_dir / path
    if not p.exists():
        return f"Error: file not found: {path}"
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    end = min(len(lines), end)
    selected = lines[start - 1:end]
    if not selected:
        return f"Error: no lines in range {start}-{end} (file has {len(lines)} lines)"
    return "\n".join(f"{start + i}: {l}" for i, l in enumerate(selected))


def _tool_search_file(args: dict, work_dir: Path, **_) -> str:
    path = args.get("path", "")
    query = args.get("query", "")
    p = work_dir / path
    if not p.exists():
        return f"Error: file not found: {path}"
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(query), re.IGNORECASE)
    matches = [(i + 1, l) for i, l in enumerate(lines) if pattern.search(l)]
    if not matches:
        return f"No matches for '{query}' in {path}"
    return "\n".join(f"{lineno}: {text}" for lineno, text in matches[:_MAX_SEARCH_RESULTS])


def _tool_search_repo(args: dict, work_dir: Path, **_) -> str:
    query = args.get("query", "")
    if not query:
        return "Error: query is required"
    try:
        r = subprocess.run(
            ["git", "grep", "-n", "-i", "-I", "--", query],
            cwd=work_dir, capture_output=True, text=True, timeout=15,
        )
        lines = r.stdout.splitlines()
        if lines:
            return "\n".join(lines[:_MAX_SEARCH_RESULTS])
    except Exception:
        pass
    try:
        r = subprocess.run(
            ["grep", "-rn", "-i", "--include=*.py", "--include=*.js", "--include=*.ts",
             "--include=*.md", query, "."],
            cwd=work_dir, capture_output=True, text=True, timeout=15,
        )
        lines = r.stdout.splitlines()
        return "\n".join(lines[:_MAX_SEARCH_RESULTS]) if lines else f"No matches for '{query}'"
    except Exception as e:
        return f"Search error: {e}"


def _tool_run_command(args: dict, work_dir: Path, **_) -> str:
    if not config.AGENT_ALLOW_RUN_COMMAND:
        return (
            "run_command is disabled. "
            "Set agent.allow_run_command = true in .orchestrator.toml to enable."
        )
    cmd = str(args.get("cmd", "")).strip()
    if not cmd:
        return "Error: cmd is required"
    try:
        r = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=30, cwd=work_dir
        )
        out = (r.stdout + r.stderr).strip()
        if len(out) > _MAX_CMD_CHARS:
            half = _MAX_CMD_CHARS // 2
            out = out[:half] + "\n... [truncated] ...\n" + out[-half:]
        return out or f"(exit {r.returncode}, no output)"
    except subprocess.TimeoutExpired:
        return "Error: command timed out after 30s"
    except Exception as e:
        return f"Error: {e}"


def _tool_run_tests(args: dict, work_dir: Path, branch: str, task_id: str) -> str:
    tools = [t for t in config.CYCLE_TOOLS if t.get("type", "test") in ("test", "")]
    if not tools:
        tools = config.CYCLE_TOOLS  # fallback: run all if none tagged
    if not tools:
        return "No test tools configured in [cycle].tools"
    return _agent_summarize_test_results(run_tools(tools, work_dir, branch, task_id))


def _tool_run_linter(args: dict, work_dir: Path, branch: str, task_id: str) -> str:
    tools = [t for t in config.CYCLE_TOOLS if t.get("type", "lint") in ("lint", "")]
    if not tools:
        tools = config.CYCLE_TOOLS  # fallback: run all if none tagged
    if not tools:
        return "No linter tools configured in [cycle].tools"
    return _agent_summarize_linter_results(run_tools(tools, work_dir, branch, task_id))


def _agent_combined_run_output(r: dict) -> str:
    parts = []
    if r.get("stdout"):
        parts.append(r["stdout"])
    if r.get("stderr"):
        parts.append(r["stderr"])
    return "\n".join(parts)


def _agent_truncate_msg(msg: str, max_len: int) -> str:
    one = " ".join(msg.split())
    if len(one) <= max_len:
        return one
    return one[: max_len - 3] + "..."


def _agent_first_py_trace_line(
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


def _agent_parse_test_failures(text: str) -> tuple[list[str], int]:
    """
    Parse test output into short human-readable failure lines and a total count.

    Recognises pytest short-summary (FAILED/ERROR), Jest (FAIL lines), and a
    small unittest hook. Falls back to one excerpt line if nothing matches.
    """
    entries: list[str] = []
    seen_loc: set[str] = set()

    for m in re.finditer(r"^(FAILED|ERROR)\s+(\S+)\s*-\s*(.+)$", text, re.MULTILINE):
        loc = m.group(2).strip()
        msg = _agent_truncate_msg(m.group(3).strip(), _AGENT_TEST_MSG_CHARS)
        if loc in seen_loc:
            continue
        seen_loc.add(loc)
        _fpath, lineno = _agent_first_py_trace_line(text, m.end())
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
            line = _agent_truncate_msg(f"{m.group(1)}: {m.group(2)}", 120)
            key = line[:80]
            if key not in seen_loc:
                seen_loc.add(key)
                entries.append(line)

    if not entries:
        blob = " ".join(text.split())
        if blob:
            entries.append(_agent_truncate_msg(blob, 160))
        return (entries, max(1, len(entries)))

    total = total_py if total_py > 0 else len(entries)
    return (entries, max(total, len(entries)))


def _agent_summarize_test_results(results: list[dict]) -> str:
    if not results:
        return "tests ok"
    if all(r.get("exit_code", -1) == 0 for r in results):
        return "tests ok"

    failing = [r for r in results if r.get("exit_code", -1) != 0]
    merged = "\n\n".join(
        f"--- {r['name']} (exit {r['exit_code']}) ---\n{_agent_combined_run_output(r)}"
        for r in failing
    )

    hard_fail = [r for r in failing if r.get("exit_code") == -1]
    if hard_fail and not merged.strip():
        names = ", ".join(r["name"] for r in hard_fail)
        return f"Tests not ok. Tool(s) timed out or crashed: {names}."

    shown, total = _agent_parse_test_failures(merged)
    head = shown[:_AGENT_TEST_FAILURES_TO_SHOW]
    rest = max(0, total - len(head))
    body = ", ".join(head)
    if rest > 0:
        body += f" and {rest} other test(s)"
    return f"Tests not ok. Failed {body}."


# Ruff / mypy-ish: path:line:col: code message  OR  path:line: message
_RE_LINTER_DIAG = re.compile(
    r"^([^\s:]+\.(?:py|pyi|js|cjs|mjs|ts|tsx|jsx|vue|rs|go|java|kt|md)):(\d+)(?::(\d+))?:\s*(.+)$",
    re.MULTILINE,
)


def _agent_parse_linter_issues(text: str) -> tuple[list[str], int]:
    raw: list[tuple[str, str, str]] = []
    for m in _RE_LINTER_DIAG.finditer(text):
        path, line, _col, rest = m.group(1), m.group(2), m.group(3), m.group(4)
        rest = rest.strip()
        msg = _agent_truncate_msg(rest, _AGENT_LINTER_MSG_CHARS)
        raw.append((path, line, msg))

    if not raw:
        current = ""
        for line in text.splitlines():
            fm = re.match(r"^(/[^\s:]+\.(?:js|ts|tsx|jsx|cjs|mjs))\s*$", line.strip())
            if fm:
                current = fm.group(1)
                continue
            em = re.match(r"^\s*(\d+):(\d+)\s+(error|warning)\s+(.+)$", line)
            if em and current:
                msg = _agent_truncate_msg(em.group(4).strip(), _AGENT_LINTER_MSG_CHARS)
                raw.append((current, em.group(1), msg))

    if not raw:
        return ([], 0)

    lines_out = [f"{p}:{ln} → {msg}" for p, ln, msg in raw[:_AGENT_LINTER_ISSUES_TO_SHOW]]
    total = len(raw)
    return (lines_out, total)


def _agent_summarize_linter_results(results: list[dict]) -> str:
    if not results:
        return "linter ok"
    if all(r.get("exit_code", -1) == 0 for r in results):
        return "linter ok"

    failing = [r for r in results if r.get("exit_code", -1) != 0]
    merged = "\n\n".join(
        f"--- {r['name']} (exit {r['exit_code']}) ---\n{_agent_combined_run_output(r)}"
        for r in failing
    )

    lines, total = _agent_parse_linter_issues(merged)
    if total == 0:
        excerpt = _agent_truncate_msg(merged.replace("\n", " "), 220)
        return f"Linter not ok (no structured diagnostics). Excerpt: {excerpt}"

    shown = len(lines)
    if total <= shown:
        return f"Linter not ok. {total} issue(s):\n" + "\n".join(lines)
    more = total - shown
    return (
        f"Linter not ok. {total} issue(s), showing {shown} (top {shown}; {more} more):\n"
        + "\n".join(lines)
    )


# ── Registry ──────────────────────────────────────────────────────────────────

TOOL_REGISTRY: dict[str, dict] = {
    "get_code": {
        "description": "Get the full content of a file",
        "params": {"path": "relative file path from project root"},
        "handler": _tool_get_code,
    },
    "get_function": {
        "description": "Get the source of a specific function or method",
        "params": {"path": "relative file path", "name": "function or method name"},
        "handler": _tool_get_function,
    },
    "get_lines": {
        "description": "Get a line range from a file (1-indexed, inclusive)",
        "params": {"path": "relative file path", "start": "start line", "end": "end line"},
        "handler": _tool_get_lines,
    },
    "search_file": {
        "description": "Search for a pattern within a single file; returns matching lines with numbers",
        "params": {"path": "relative file path", "query": "search term or regex"},
        "handler": _tool_search_file,
    },
    "search_repo": {
        "description": "Search for a pattern across all tracked files in the repo",
        "params": {"query": "search term or regex"},
        "handler": _tool_search_repo,
    },
    "run_command": {
        "description": "Run a shell command in the project directory (requires allow_run_command config)",
        "params": {"cmd": "shell command"},
        "handler": _tool_run_command,
    },
    "run_tests": {
        "description": (
            "Run configured [cycle].tools tests; returns a short summary "
            "(e.g. 'tests ok' or a few failures + count of the rest)"
        ),
        "params": {},
        "handler": _tool_run_tests,
    },
    "run_linter": {
        "description": (
            "Run configured [cycle].tools linters; returns a short summary "
            "(e.g. 'linter ok' or up to 10 issues + total count)"
        ),
        "params": {},
        "handler": _tool_run_linter,
    },
}


def execute_tool(name: str, args: dict, work_dir: Path, branch: str = "", task_id: str = "") -> str:
    """Dispatch a tool call by name. Returns the result as a string."""
    entry = TOOL_REGISTRY.get(name)
    if not entry:
        available = ", ".join(TOOL_REGISTRY)
        return f"Error: unknown tool '{name}'. Available: {available}"
    param_str = ", ".join(f"{k}={v!r}" for k, v in args.items()) if args else ""
    log.info("  [tool] %s(%s)", name, param_str)
    try:
        result = entry["handler"](args, work_dir=work_dir, branch=branch, task_id=task_id)
    except Exception as e:
        log.warning("  [tool] %s raised: %s", name, e)
        result = f"Error: {e}"
    log.info("  [tool] %s → %d chars", name, len(result))
    return result


def build_tools_prompt(enabled_tools: list[str] | None = None) -> str:
    """Return the tool documentation block to prepend to a system prompt."""
    subset = (
        {k: v for k, v in TOOL_REGISTRY.items() if k in enabled_tools}
        if enabled_tools is not None
        else TOOL_REGISTRY
    )
    if not subset:
        return ""
    lines = [
        "## Available Tools",
        "",
        "To call a tool, output ONLY a JSON object with a \"tool\" key:",
        '  {"tool": "tool_name", "args": {"param": "value"}}',
        "",
        "Tools:",
    ]
    for name, entry in subset.items():
        params_str = ", ".join(
            f"{k}: {v}" for k, v in entry["params"].items()
        ) if entry["params"] else "(no args)"
        lines.append(f"  {name}({params_str}) — {entry['description']}")
    lines += [
        "",
        "Call tools as many times as needed. When you have enough context,",
        "output the final JSON response (no \"tool\" key).",
    ]
    return "\n".join(lines)
