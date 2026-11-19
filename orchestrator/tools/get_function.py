"""Agent tool: extract a function or method body from a Python file."""

import ast
from pathlib import Path


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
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


ENTRY = {
    "description": "Get the source of a specific function or method",
    "params": {"path": "relative file path", "name": "function or method name"},
    "handler": run,
}
