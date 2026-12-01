"""
Per-language syntax checks for edited source files (post-apply_edits).

Python uses AST parse (no subprocess). Node.js uses ``node --check`` for plain
JavaScript. TypeScript runs ``tsc --noEmit`` once per affected stack root when
a ``tsconfig.json`` exists and the project profile includes a ``nodejs`` stack.
"""

from __future__ import annotations

import ast
import logging
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .autodetect import ProjectProfile

log = logging.getLogger(__name__)

SYNTAX_TOOL_NAME = "syntax-check"

# Repo-relative paths with these suffixes are candidates for per-language syntax checks.
SOURCE_SYNTAX_SUFFIXES: tuple[str, ...] = (
    ".py",
    ".pyi",
    ".js",
    ".mjs",
    ".cjs",
    ".jsx",
    ".ts",
    ".tsx",
)

# Paths passed in are repo-relative; normalize like executor.normalize_repo_rel_path.
def _norm_rel(p: str) -> str:
    return p.replace("\\", "/").strip().lstrip("./")


def _failure(stderr: str) -> dict:
    return {
        "name": SYNTAX_TOOL_NAME,
        "stdout": "",
        "stderr": stderr.strip(),
        "exit_code": 1,
        "status": "finding",
    }


def check_python_sources(paths: list[str], work_dir: Path) -> list[dict]:
    """Parse each ``.py`` / ``.pyi`` with :func:`ast.parse`; return tool-style failure dicts."""
    failures: list[dict] = []
    for rel_path in paths:
        if not rel_path.endswith((".py", ".pyi")):
            continue
        p = work_dir / rel_path
        if not p.exists():
            continue
        try:
            ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=rel_path)
        except SyntaxError as exc:
            context = f"  {exc.text.rstrip()}" if exc.text else ""
            stderr = f"SyntaxError: {exc.msg}\n  --> {rel_path}:{exc.lineno}\n{context}"
            log.warning("Syntax error in %s line %s: %s", rel_path, exc.lineno, exc.msg)
            failures.append(_failure(stderr))
    return failures


def _path_under_stack_root(path: str, stack_root: str) -> bool:
    n = _norm_rel(path)
    root = _norm_rel(stack_root)
    if root == ".":
        return True
    return n == root or n.startswith(root + "/")


def _rel_inside_stack(path: str, stack_root: str) -> str:
    """Path relative to stack root (for cwd + file argument)."""
    n = _norm_rel(path)
    root = _norm_rel(stack_root)
    if root == ".":
        return n
    prefix = root + "/"
    return n[len(prefix) :] if n.startswith(prefix) else n


def _check_node_js_files(paths: list[str], work_dir: Path, stack_root: str) -> list[dict]:
    failures: list[dict] = []
    node = shutil.which("node")
    if not node:
        log.debug("node not on PATH — skipping JS syntax check")
        return failures
    cwd = work_dir if stack_root in (".", "") else work_dir / stack_root
    if not cwd.is_dir():
        return failures
    for rel in paths:
        if not rel.endswith((".js", ".mjs", ".cjs")):
            continue
        inner = _rel_inside_stack(rel, stack_root)
        if not inner or inner.endswith("/"):
            continue
        target = cwd / inner
        if not target.is_file():
            continue
        try:
            r = subprocess.run(
                [node, "--check", str(target)],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(_failure(f"{rel}: {exc}"))
            continue
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "(no output)").strip()
            log.warning("node --check failed for %s: %s", rel, err.splitlines()[:1])
            failures.append(_failure(f"{rel}\n{err}"))
    return failures


def _check_typescript_once(work_dir: Path, stack_root: str, paths: list[str]) -> list[dict]:
    """Single ``tsc --noEmit`` per stack root when any edited path is ``.ts`` / ``.tsx``."""
    ts_hits = [
        p for p in paths
        if p.endswith((".ts", ".tsx")) and _path_under_stack_root(p, stack_root)
    ]
    if not ts_hits:
        return []
    cwd = work_dir if stack_root in (".", "") else work_dir / stack_root
    if not (cwd / "tsconfig.json").is_file():
        return []
    npx = shutil.which("npx")
    if not npx:
        log.debug("npx not on PATH — skipping tsc for %s", stack_root)
        return []
    try:
        r = subprocess.run(
            [npx, "--yes", "tsc", "--noEmit"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [_failure(f"tsc ({stack_root}): {exc}")]
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "(no output)").strip()
        log.warning("tsc --noEmit failed under %s", cwd)
        return [_failure(f"tsc --noEmit ({stack_root})\n{err}")]
    return []


def check_syntax(paths: list[str], work_dir: Path, profile: ProjectProfile | None) -> list[dict]:
    """
    Run language-appropriate syntax checks for ``paths`` (repo-relative).

    Always validates ``.py`` / ``.pyi`` with :func:`check_python_sources` when such paths
    are present. When ``profile`` lists ``nodejs`` stacks, also runs ``node --check`` on
    edited JS under each stack root and ``tsc --noEmit`` once per root when TS paths exist.
    """
    seen: dict[str, None] = {}
    norm_paths = []
    for p in paths:
        n = _norm_rel(p)
        if n and n not in seen:
            seen[n] = None
            norm_paths.append(n)

    failures: list[dict] = []

    py_paths = [p for p in norm_paths if p.endswith((".py", ".pyi"))]
    if py_paths:
        failures.extend(check_python_sources(py_paths, work_dir))

    stacks = list(profile.stacks) if profile and getattr(profile, "stacks", None) else []
    for stack in stacks:
        if stack.stack_type != "nodejs":
            continue
        root = stack.root or "."
        under = [p for p in norm_paths if _path_under_stack_root(p, root)]
        js_paths = [p for p in under if p.endswith((".js", ".mjs", ".cjs"))]
        failures.extend(_check_node_js_files(js_paths, work_dir, root))
        failures.extend(_check_typescript_once(work_dir, root, under))

    return failures
