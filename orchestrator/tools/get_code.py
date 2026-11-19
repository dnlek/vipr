"""Agent tool: read full file content (truncated if very large)."""

from pathlib import Path

from orchestrator.tools._constants import MAX_FILE_CHARS


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    path = args.get("path", "")
    p = work_dir / path
    if not p.exists():
        return f"Error: file not found: {path}"
    content = p.read_text(encoding="utf-8", errors="replace")
    if len(content) > MAX_FILE_CHARS:
        half = MAX_FILE_CHARS // 2
        content = (
            content[:half]
            + f"\n... [truncated — {len(content)} total chars] ...\n"
            + content[-half:]
        )
    return content


ENTRY = {
    "description": "Get the full content of a file",
    "params": {"path": "relative file path from project root"},
    "handler": run,
}
