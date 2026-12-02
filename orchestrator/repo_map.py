"""Repo map: tracked Python files sorted by inbound import references (and optional keyword)."""

from __future__ import annotations

import ast
import logging
import subprocess
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

_SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git", ".tox", "dist", "build"}
_MAP_CHAR_LIMIT = 3000
# When keyword is set, only read file bodies for content counts on this many paths
# (highest inbound-import rank first) to bound I/O on huge repos.
_MAX_KEYWORD_CONTENT_FILES = 500


def _count_ci(haystack: str, needle: str) -> int:
    if not needle:
        return 0
    return haystack.lower().count(needle.lower())


def _keyword_path_hits(rel_path: str, keyword: str) -> int:
    return _count_ci(rel_path.replace("\\", "/"), keyword)


def _keyword_content_hits(
    work_dir: Path, rel_path: str, keyword: str, max_bytes: int = 262_144
) -> int:
    p = work_dir / rel_path
    if not p.is_file():
        return 0
    try:
        raw = p.read_bytes()
    except OSError:
        return 0
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        return 0
    return _count_ci(text, keyword)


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
    """Map importable dotted module names to relative paths (last wins on collision)."""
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


def compute_import_ref_counts(work_dir: Path) -> tuple[list[str], dict[str, int]]:
    """Return all tracked ``.py`` paths and inbound reference counts (importing files per path)."""
    py_files = sorted(_list_python_files(work_dir))
    if not py_files:
        return [], {}
    py_set = set(py_files)
    module_to_path = _build_module_index(py_files)
    ref_counts: dict[str, int] = dict.fromkeys(py_files, 0)

    for rel_path in py_files:
        for target in _import_targets(rel_path, work_dir, module_to_path, py_set):
            ref_counts[target] = ref_counts.get(target, 0) + 1

    return py_files, ref_counts


def compute_import_edges(work_dir: Path) -> dict[str, set[str]]:
    """Return ``{importer: {imported paths}}`` for every tracked ``.py`` file."""
    py_files = sorted(_list_python_files(work_dir))
    py_set = set(py_files)
    module_to_path = _build_module_index(py_files)
    edges = {p: _import_targets(p, work_dir, module_to_path, py_set) for p in py_files}
    for p in py_files:
        edges[p] |= _call_targets(p, work_dir, module_to_path, py_set)
    return edges


def _parse(work_dir: Path, rel_path: str) -> ast.Module | None:
    try:
        return ast.parse((work_dir / rel_path).read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, OSError):
        return None


def _call_targets(
    rel_path: str, work_dir: Path, module_to_path: dict[str, str], py_set: set[str]
) -> set[str]:
    """Files B that define (top level) a bare name this file imports from B and calls."""
    tree = _parse(work_dir, rel_path)
    if tree is None:
        return set()
    imported: dict[str, tuple[str, str]] = {}  # local name -> (target path, original name)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = _import_from_base(rel_path, node)
            t = _resolve_module(base, module_to_path, py_set) if base else None
            if t and t != rel_path:
                for alias in node.names:
                    if alias.name != "*":
                        imported[alias.asname or alias.name] = (t, alias.name)
    if not imported:
        return set()
    called = {
        n.func.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in imported
    }
    out: set[str] = set()
    defs_cache: dict[str, set[str]] = {}
    for name in called:
        target, orig = imported[name]
        if target not in defs_cache:
            t_tree = _parse(work_dir, target)
            defs_cache[target] = (
                {
                    n.name
                    for n in t_tree.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                }
                if t_tree
                else set()
            )
        if orig in defs_cache[target]:
            out.add(target)
    return out


def pagerank(
    edges: dict[str, set[str]], damping: float = 0.85, iters: int = 30
) -> dict[str, float]:
    """Power-iteration PageRank (importer -> imported); dangling nodes spread evenly."""
    nodes = set(edges)
    for targets in edges.values():
        nodes |= targets
    n = len(nodes)
    if not n:
        return {}
    rank = dict.fromkeys(nodes, 1.0 / n)
    for _ in range(iters):
        dangling = sum(r for p, r in rank.items() if not edges.get(p))
        base = (1.0 - damping) / n + damping * dangling / n
        new = dict.fromkeys(nodes, base)
        for src, targets in edges.items():
            if targets:
                share = damping * rank[src] / len(targets)
                for t in targets:
                    new[t] += share
        rank = new
    return rank


def rank_python_paths(
    work_dir: Path,
    py_files: list[str],
    ref_counts: dict[str, int] | dict[str, float],
    keyword: str | None,
) -> list[tuple[str, float, int]]:
    """
    Sort paths: default by inbound refs (desc), then path.

    If ``keyword`` is non-empty: paths with the substring in path or file content rank first;
    within that group by keyword hit count (desc), then inbound refs (desc), then path.
    """
    kw = (keyword or "").strip()
    if not kw:
        ordered = sorted(py_files, key=lambda p: (-ref_counts.get(p, 0), p))
        return [(p, ref_counts.get(p, 0), 0) for p in ordered]

    path_kw = {p: _keyword_path_hits(p, kw) for p in py_files}
    by_ref = sorted(py_files, key=lambda p: (-ref_counts.get(p, 0), p))
    if len(py_files) > _MAX_KEYWORD_CONTENT_FILES:
        scan_set = set(by_ref[:_MAX_KEYWORD_CONTENT_FILES])
        log.info(
            "repo_map keyword: content scan limited to %d/%d files (by import rank)",
            _MAX_KEYWORD_CONTENT_FILES,
            len(py_files),
        )
    else:
        scan_set = set(py_files)

    content_kw: dict[str, int] = {}
    for p in py_files:
        if p in scan_set:
            content_kw[p] = _keyword_content_hits(work_dir, p, kw)
        else:
            content_kw[p] = 0

    total_kw = {p: path_kw[p] + content_kw[p] for p in py_files}

    def sort_key(p: str) -> tuple:
        t = total_kw[p]
        matched = 1 if t > 0 else 0
        return (-matched, -t, -ref_counts.get(p, 0), p)

    ordered = sorted(py_files, key=sort_key)
    return [(p, ref_counts.get(p, 0), total_kw[p]) for p in ordered]


def format_repo_map(
    work_dir: Path,
    *,
    keyword: str | None = None,
    show_scores: bool = False,
) -> str:
    """
    Build the repo map string (header + ranked paths, char- and count-capped).

    ``show_scores``: when True, append `` refs=N kw=M`` per line (tool output).
    """
    edges = compute_import_edges(work_dir)
    py_files = sorted(edges)
    if not py_files:
        return ""

    scores = pagerank(edges)
    ranked = rank_python_paths(work_dir, py_files, scores, keyword)
    omitted_rank = 0
    max_paths = int(getattr(config, "MAX_REPO_MAP_FILES", 80) or 80)
    if len(ranked) > max_paths:
        omitted_rank = len(ranked) - max_paths
        ranked = ranked[:max_paths]

    lines: list[str] = []
    total_chars = 0
    omitted_char = 0
    for rel_path, refs, kw_hits in ranked:
        if show_scores:
            row = f"{rel_path}  refs={refs:.4g} kw={kw_hits}"
        else:
            row = rel_path
        sep = 1 if lines else 0
        if total_chars + sep + len(row) > _MAP_CHAR_LIMIT:
            omitted_char += 1
            continue
        lines.append(row)
        total_chars += sep + len(row)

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

    if (keyword or "").strip():
        hdr = (
            "## Repo Map\n"
            "(Python files: keyword matches in path or content first, then by keyword frequency "
            "and inbound import refs — use get_lines, get_function, search_file, or get_code for "
            "contents)\n"
        )
    else:
        hdr = (
            "## Repo Map\n"
            "(Python files, most referenced by other project files first — "
            "use get_lines, get_function, search_file, or get_code for contents)\n"
        )
    return hdr + body


def build_repo_map(work_dir: Path) -> str:
    """Plain ranked path list (no per-line scores) for prompts when agent tools are off."""
    return format_repo_map(work_dir, keyword=None, show_scores=False)
