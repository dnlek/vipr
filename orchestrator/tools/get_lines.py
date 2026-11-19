"""Agent tool: read a 1-indexed inclusive line range from a file."""

from pathlib import Path


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    path = args.get("path", "")
    start = max(1, int(args.get("start", 1)))
    end = int(args.get("end", start))
    p = work_dir / path
    if not p.exists():
        return f"Error: file not found: {path}"
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    end = min(len(lines), end)
    selected = lines[start - 1 : end]
    if not selected:
        return f"Error: no lines in range {start}-{end} (file has {len(lines)} lines)"
    return "\n".join(f"{start + i}: {line}" for i, line in enumerate(selected))


ENTRY = {
    "description": "Get a line range from a file (1-indexed, inclusive)",
    "params": {"path": "relative file path", "start": "start line", "end": "end line"},
    "handler": run,
}
