"""Agent tool: search across the repository (git grep, then grep fallback)."""

import subprocess
from pathlib import Path

from orchestrator.tools._constants import MAX_SEARCH_RESULTS


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    query = args.get("query", "")
    if not query:
        return "Error: query is required"
    try:
        r = subprocess.run(
            ["git", "grep", "-n", "-i", "-I", "--", query],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=15,
        )
        lines = r.stdout.splitlines()
        if lines:
            return "\n".join(lines[:MAX_SEARCH_RESULTS])
    except Exception:
        pass
    try:
        r = subprocess.run(
            [
                "grep",
                "-rn",
                "-i",
                "--include=*.py",
                "--include=*.js",
                "--include=*.ts",
                "--include=*.md",
                query,
                ".",
            ],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=15,
        )
        lines = r.stdout.splitlines()
        return "\n".join(lines[:MAX_SEARCH_RESULTS]) if lines else f"No matches for '{query}'"
    except Exception as e:
        return f"Search error: {e}"


ENTRY = {
    "description": "Search for a pattern across all tracked files in the repo",
    "params": {"query": "search term or regex"},
    "handler": run,
}
