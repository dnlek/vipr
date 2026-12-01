"""Agent tool: move or rename a file or directory inside the project work tree only."""

from __future__ import annotations

import shutil
from pathlib import Path


def _strict_relative_path(work_dir: Path, rel: str) -> Path:
    """
    Resolve `rel` under work_dir and ensure the result stays inside work_dir.

    Rejects absolute paths, ``..`` segments, and anything that escapes the repo root.
    """
    raw = (rel or "").strip()
    if not raw:
        raise ValueError("path is empty")
    if Path(raw).is_absolute():
        raise ValueError("absolute paths are not allowed")
    parts = Path(raw).parts
    if ".." in parts:
        raise ValueError(".. is not allowed in paths")

    root = work_dir.resolve()
    target = (root / raw).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("path escapes project root") from exc
    return target


def _blocked_git_path(rel: str) -> bool:
    n = rel.replace("\\", "/").strip().lstrip("./")
    return n == ".git" or n.startswith(".git/")


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    src = str(args.get("from") or args.get("source") or args.get("src") or "").strip()
    dst = str(args.get("to") or args.get("destination") or args.get("dest") or "").strip()
    if not src or not dst:
        return "Error: move_path requires 'from' and 'to' (repo-relative paths)"
    if src == dst:
        return "Error: source and destination are the same"
    if _blocked_git_path(src) or _blocked_git_path(dst):
        return "Error: moves touching .git are not allowed"

    try:
        p_src = _strict_relative_path(work_dir, src)
        p_dst = _strict_relative_path(work_dir, dst)
    except ValueError as e:
        return f"Error: {e}"

    root = work_dir.resolve()
    if p_src == root:
        return "Error: cannot move the project root directory"

    if not p_src.exists():
        return f"Error: source not found: {src}"
    if p_dst.exists():
        return f"Error: destination already exists: {dst} (refusing to overwrite)"

    # Destination must not point inside source when moving a tree (shutil.move handles)
    try:
        p_dst.relative_to(p_src)
    except ValueError:
        pass
    else:
        return "Error: destination cannot be inside the source path"

    p_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p_src), str(p_dst))
    return f"Moved {src} -> {dst}"


ENTRY = {
    "description": (
        "Move or rename a file or directory within the project; both paths must be "
        "repo-relative and stay under the project root (no .. escapes, no absolute paths)"
    ),
    "params": {
        "from": "source path relative to project root",
        "to": "destination path relative to project root",
    },
    "handler": run,
}
