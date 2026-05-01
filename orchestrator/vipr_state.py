"""
Local `.vipr/` workspace state (file content hashes for change tracking).

`files.json` shape: ``{"path/to/file": {"hash": "<sha256>", ...}}`` — extra keys per path are
preserved across syncs when paths still exist.

Indexed paths:

- **Git work tree:** ``git ls-files --cached --others --exclude-standard`` (tracked + untracked
  non-ignored; respects all ``.gitignore`` / exclude rules). Then drops paths under ``__pycache__``
  or ``node_modules`` by default.
- **No ``.git``:** recursive walk; skips noisy dirs; paths matching merged ``.gitignore`` rules
  (:class:`pathspec.gitignore.GitIgnoreSpec`) are omitted, plus ``__pycache__`` / ``node_modules``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from pathspec.gitignore import GitIgnoreSpec

from . import config

log = logging.getLogger(__name__)

VIPR_DIR_NAME = ".vipr"
FILES_JSON_NAME = "files.json"

_SKIP_PARTS = frozenset({
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
})


def vipr_dir(work_dir: Path) -> Path:
    return work_dir / VIPR_DIR_NAME


def files_json_path(work_dir: Path) -> Path:
    return vipr_dir(work_dir) / FILES_JSON_NAME


def _default_skip_relpath(rel: str) -> bool:
    """Always skip ``__pycache__`` and ``node_modules`` path segments (even if tracked)."""
    parts = rel.replace("\\", "/").split("/")
    return "__pycache__" in parts or "node_modules" in parts


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _git_indexed_paths(work_dir: Path) -> list[str] | None:
    """Tracked + untracked non-ignored paths (same rules as ``git status`` / ``.gitignore``)."""
    try:
        r = subprocess.run(
            [
                config.GIT_CMD,
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ],
            cwd=work_dir,
            capture_output=True,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.debug("git ls-files failed: %s", exc)
        return None
    if r.returncode != 0:
        return None
    raw = r.stdout or b""
    out: list[str] = []
    for b in raw.split(b"\0"):
        if not b:
            continue
        try:
            s = b.decode("utf-8")
        except UnicodeDecodeError:
            s = b.decode("utf-8", errors="surrogateescape")
        s = s.replace("\\", "/").strip()
        if s and not s.startswith(f"{VIPR_DIR_NAME}/") and s != VIPR_DIR_NAME:
            out.append(s)
    return out


def _transform_gitignore_line(rel_dir: str, stripped: str) -> str | None:
    """Turn one ``.gitignore`` line into a repo-root-relative pattern for :class:`GitIgnoreSpec`."""
    if not stripped or stripped.startswith("#"):
        return None
    neg = stripped.startswith("!")
    body = stripped[1:] if neg else stripped
    body = body.rstrip()
    if not body:
        return None
    prefix = "!" if neg else ""
    if rel_dir == ".":
        return prefix + body
    if body.startswith("/"):
        return prefix + f"{rel_dir}/{body[1:]}"
    return prefix + f"{rel_dir}/**/{body}"


def _collect_gitignore_pattern_lines(work_dir: Path) -> list[str]:
    """Merge all ``.gitignore`` files into lines GitIgnoreSpec understands (repo-relative)."""
    wd = work_dir.resolve()
    candidates = [
        p
        for p in wd.rglob(".gitignore")
        if ".git" not in p.parts and VIPR_DIR_NAME not in p.parts
    ]
    candidates.sort(key=lambda p: (len(p.relative_to(wd).parts), p.as_posix()))

    lines_out: list[str] = []
    for gi in candidates:
        try:
            raw_lines = gi.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        try:
            rel_dir = gi.parent.resolve().relative_to(wd).as_posix()
        except ValueError:
            continue
        for raw in raw_lines:
            t = _transform_gitignore_line(rel_dir, raw.strip())
            if t is not None:
                lines_out.append(t)
    return lines_out


def _walk_with_gitignores(work_dir: Path) -> list[str]:
    """Walk *work_dir* for files, skipping ``.git`` / ``.vipr``, ``_SKIP_PARTS``, and gitignores."""
    wd = work_dir.resolve()
    pattern_lines = _collect_gitignore_pattern_lines(wd)
    try:
        spec = GitIgnoreSpec.from_lines(pattern_lines) if pattern_lines else None
    except Exception as exc:
        log.warning("Could not compile merged .gitignore patterns: %s", exc)
        spec = None

    found: list[str] = []
    for p in wd.rglob("*"):
        if not p.is_file():
            continue
        try:
            rel = p.relative_to(wd).as_posix()
        except ValueError:
            continue
        if rel.startswith(f"{VIPR_DIR_NAME}/") or rel == VIPR_DIR_NAME:
            continue
        if _SKIP_PARTS.intersection(p.parts):
            continue
        if spec is not None and spec.match_file(rel):
            continue
        found.append(rel)
    return found


def list_indexed_paths(work_dir: Path) -> list[str]:
    wd = work_dir.resolve()
    paths: list[str]
    if (wd / ".git").is_dir():
        git_paths = _git_indexed_paths(wd)
        paths = git_paths if git_paths is not None else _walk_with_gitignores(wd)
    else:
        paths = _walk_with_gitignores(wd)

    return sorted({p for p in paths if not _default_skip_relpath(p)})


def load_existing_files_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, dict):
            out[k.replace("\\", "/")] = dict(v)
    return out


def sync_vipr_files_json(work_dir: Path) -> dict[str, int | str]:
    """
    Ensure ``.vipr/`` exists, then rewrite ``files.json`` with SHA-256 hashes for all indexed paths.

    Merges each path's existing dict (except ``hash``) so future metadata survives. Removes
    entries for paths that no longer exist.
    """
    work_dir = work_dir.resolve()
    vdir = vipr_dir(work_dir)
    vdir.mkdir(parents=True, exist_ok=True)
    json_path = files_json_path(work_dir)

    previous = load_existing_files_json(json_path)
    paths = list_indexed_paths(work_dir)

    new_index: dict[str, dict[str, Any]] = {}
    updated = 0
    unchanged = 0
    for rel in paths:
        fp = work_dir / rel
        if not fp.is_file():
            continue
        try:
            digest = _sha256_file(fp)
        except OSError:
            log.warning("vipr index: could not read %s — skipping", rel)
            continue
        prior = previous.get(rel, {})
        if not isinstance(prior, dict):
            prior = {}
        entry: dict[str, Any] = {k: v for k, v in prior.items() if k != "hash"}
        entry["hash"] = digest
        new_index[rel] = entry
        old_h = prior.get("hash") if isinstance(prior.get("hash"), str) else None
        if old_h == digest:
            unchanged += 1
        else:
            updated += 1

    json_path.write_text(
        json.dumps(new_index, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    removed = len(previous) - len(set(previous) & set(new_index))
    n = len(new_index)
    log.info(
        "vipr index: %d file(s) → %s (%d updated hash, %d unchanged, %d dropped)",
        n,
        json_path.relative_to(work_dir),
        updated,
        unchanged,
        max(0, removed),
    )
    return {
        "total": n,
        "hash_updated": updated,
        "hash_unchanged": unchanged,
        "removed_stale_paths": max(0, removed),
        "json_path": str(json_path),
    }
