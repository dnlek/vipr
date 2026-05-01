"""Agent tool: search within a single file."""

import re
from pathlib import Path

from orchestrator.tools._constants import MAX_SEARCH_RESULTS


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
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
    matches = [(i + 1, line) for i, line in enumerate(lines) if pattern.search(line)]
    if not matches:
        return f"No matches for '{query}' in {path}"
    return "\n".join(f"{lineno}: {text}" for lineno, text in matches[:MAX_SEARCH_RESULTS])


ENTRY = {
    "description": (
        "Search for a pattern within a single file; returns matching lines with numbers"
    ),
    "params": {"path": "relative file path", "query": "search term or regex"},
    "handler": run,
}
