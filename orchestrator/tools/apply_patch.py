"""Agent tool: apply a unified diff to the working tree via ``git apply``."""

from __future__ import annotations

import subprocess
from pathlib import Path

from orchestrator.tools.move_path import _blocked_git_path, _strict_relative_path

_MAX_PATCH_CHARS = 500_000


def _strip_git_path_prefix(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1]
    for prefix in ("b/", "a/"):
        if s.startswith(prefix):
            return s[2:]
    return s


def _paths_from_unified_diff(patch: str) -> list[str]:
    """Collect repo-relative paths from ---/+++ headers (skip /dev/null)."""
    seen: dict[str, None] = {}
    for line in patch.splitlines():
        if line.startswith("--- "):
            raw = line[4:].strip()
            if raw == "/dev/null":
                continue
            rel = _strip_git_path_prefix(raw)
            if rel:
                seen.setdefault(rel, None)
        elif line.startswith("+++ "):
            raw = line[4:].strip()
            if raw == "/dev/null":
                continue
            rel = _strip_git_path_prefix(raw)
            if rel:
                seen.setdefault(rel, None)
    return list(seen.keys())


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    from orchestrator import config

    patch = str(args.get("patch") or args.get("diff") or "")
    if not patch.strip():
        return (
            "Error: apply_patch requires a non-empty «patch» string "
            "(unified diff, e.g. output of `git diff`)"
        )
    if len(patch) > _MAX_PATCH_CHARS:
        return f"Error: patch exceeds {_MAX_PATCH_CHARS} characters"

    root = work_dir.resolve()
    if not (root / ".git").exists():
        return "Error: apply_patch needs a git checkout (.git not found in work directory)"

    for rel in _paths_from_unified_diff(patch):
        if _blocked_git_path(rel):
            return f"Error: patch touches forbidden path: {rel!r}"
        try:
            _strict_relative_path(work_dir, rel)
        except ValueError as e:
            return f"Error: invalid path {rel!r}: {e}"

    try:
        proc = subprocess.run(
            [config.GIT_CMD, "apply", "--whitespace=nowarn", "-"],
            input=patch,
            text=True,
            cwd=root,
            capture_output=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return "Error: git apply timed out after 120s"
    except OSError as e:
        return f"Error: could not run git apply: {e}"

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        return f"git apply failed:\n{err}"
    return "Patch applied successfully."


ENTRY = {
    "description": (
        "Apply a unified diff to the repository working tree using git apply "
        "(paths must be repo-relative; no escapes outside the project). "
        "Use standard git unified diff format (---/+++ and @@ hunks)."
    ),
    "params": {
        "patch": "full unified diff text (same style as `git diff` output)",
    },
    "handler": run,
}
