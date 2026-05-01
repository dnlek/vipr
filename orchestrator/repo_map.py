"""Repo map: tracked Python files sorted by inbound import references."""

from __future__ import annotations

import ast
import logging
import subprocess
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

_SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git", ".tox", "dist", "build"}
_MAP_CHAR_LIMIT = 3000


def build_repo_map(work_dir: Path) -> str:
    py_files = sorted(_list_python_files(work_dir))
    if not py_files:
        return ""

    py_set = set(py_files)
    module_to_path = _build_module_index(py_files)
    ref_counts: dict[str, int] = {p: 0 for p in py_files}

    for rel_path in py_files:
        for target in _import_targets(rel_path, work_dir, module_to_path, py_set):
            ref_counts[target] = ref_counts.get(target, 0) + 1

    ordered = sorted(py_files, key=lambda p: (-ref_counts.get(p, 0), p))
    omitted_rank = 0
    max_paths = int(getattr(config, "MAX_REPO_MAP_FILES", 80) or 80)
    if len(ordered) > max_paths:
        omitted_rank = len(ordered) - max_paths
        ordered = ordered[:max_paths]

    lines: list[str] = []
    total_chars = 0
    omitted_char = 0
    for rel_path in ordered:
        sep = 1 if lines else 0
        if total_chars + sep + len(rel_path) > _MAP_CHAR_LIMIT:
            omitted_char += 1
            continue
        lines.append(rel_path)
        total_chars += sep + len(rel_path)

    if not lines:
        return ""
    body = "\n".join(lines)
    tail: list[str] = []
    if omitted_char:
        tail.append(f"{omitted_char} more path(s) omitted (char budget)")
    if omitted_rank:
        tail.append(f"{omitted_rank} lower-ranked path(s) not listed (MAX_REPO_MAP_FILES)")
    if tail:
        body += "\n... (" + "; ".join(tail) + ")"
    return (
        "## Repo Map\n"
        "(Python files, most referenced by other project files first — "
        "use get_lines, get_function, search_file, or get_code for contents)\n"
        f"{body}"
    )


def _list_python_files(work_dir: Path) -> list[str]:
    try:
        r = subprocess.run(
            ["git", "ls-files", "--", "*.py"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip():
            return [p for p in r.stdout.splitlines() if _not_noise(p)]
    except Exception:
        pass
    return [
        str(p.relative_to(work_dir))
        for p in work_dir.rglob("*.py")
        if _not_noise(str(p.relative_to(work_dir)))
    ]


def _not_noise(rel_path: str) -> bool:
    return not any(part in _SKIP_DIRS for part in Path(rel_path).parts)


def _build_module_index(py_files: list[str]) -> dict[str, str]:
    """Map importable dotted module names to relative paths (last registration wins on collision)."""
    module_to_path: dict[str, str] = {}
    for rel in py_files:
        if rel.endswith("__init__.py"):
            parts = Path(rel).parent.parts
            if parts:
                module_to_path[".".join(parts)] = rel
        else:
            mod = ".".join(Path(rel).with_suffix("").parts)
            module_to_path[mod] = rel
    return module_to_path


def _current_import_package(rel_path: str) -> str:
    """Package prefix used to resolve relative imports (PEP 328)."""
    parts = tuple(Path(rel_path).with_suffix("").parts)
    if rel_path.endswith("__init__.py"):
        return ".".join(parts)
    if len(parts) <= 1:
        return ""
    return ".".join(parts[:-1])


def _import_from_base(rel_path: str, node: ast.ImportFrom) -> str | None:
    level = node.level
    module = node.module
    if level == 0:
        return module
    pkg = _current_import_package(rel_path)
    if not pkg:
        return None
    segs = pkg.split(".")
    up = level - 1
    if len(segs) < up:
        return None
    base = ".".join(segs[:-up]) if up > 0 else pkg
    if module:
        return f"{base}.{module}" if base else module
    return base or None


def _resolve_module(name: str, module_to_path: dict[str, str], py_set: set[str]) -> str | None:
    parts = name.split(".")
    for i in range(len(parts), 0, -1):
        cand = ".".join(parts[:i])
        path = module_to_path.get(cand)
        if path and path in py_set:
            return path
    return None


def _import_targets(
    rel_path: str,
    work_dir: Path,
    module_to_path: dict[str, str],
    py_set: set[str],
) -> set[str]:
    path = work_dir / rel_path
    try:
        tree = ast.parse(
            path.read_text(encoding="utf-8", errors="replace"),
            filename=rel_path,
        )
    except (SyntaxError, OSError):
        return set()

    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                t = _resolve_module(alias.name, module_to_path, py_set)
                if t:
                    targets.add(t)
        elif isinstance(node, ast.ImportFrom):
            base_mod = _import_from_base(rel_path, node)
            if base_mod:
                t = _resolve_module(base_mod, module_to_path, py_set)
                if t:
                    targets.add(t)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    full = f"{base_mod}.{alias.name}"
                    t2 = _resolve_module(full, module_to_path, py_set)
                    if t2:
                        targets.add(t2)
    return targets
