"""
Local `.vipr/` workspace state: SQLite file index and per-file embedding chunks.

Database: ``.vipr/files.db`` with tables ``files`` (``id``, ``path`` UNIQUE, ``hash``, ``size``,
``mtime``, ``token_count``, ``last_indexed``) and ``chunks`` (token offsets, ``chunk_type``,
optional AST metadata, float32 ``embedding`` BLOB + ``model``). Chunks are rebuilt when a file's
content hash changes; unchanged hashes skip re-embedding.

Indexed paths:

- **Git work tree:** ``git ls-files --cached --others --exclude-standard`` (tracked + untracked
  non-ignored; respects all ``.gitignore`` / exclude rules). Then drops paths under ``__pycache__``
  or ``node_modules`` by default.
- **No ``.git``:** recursive walk; skips noisy dirs; paths matching merged ``.gitignore`` rules
  (:class:`pathspec.gitignore.GitIgnoreSpec`) are omitted, plus ``__pycache__`` / ``node_modules``.
"""

from __future__ import annotations

import array
import hashlib
import json
import logging
import math
import sqlite3
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import requests
import tiktoken
from pathspec.gitignore import GitIgnoreSpec

from . import config
from .chunking import assign_chunk_indices, build_chunk_specs

log = logging.getLogger(__name__)

VIPR_DIR_NAME = ".vipr"
FILES_DB_NAME = "files.db"

_FILES_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    hash TEXT NOT NULL,
    size INTEGER,
    mtime REAL,
    token_count INTEGER,
    last_indexed TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

_FILES_REQUIRED_COLUMNS = frozenset(
    {"id", "path", "hash", "size", "mtime", "token_count", "last_indexed"}
)

_CHUNKS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    chunk_type TEXT NOT NULL,
    ast_node_type TEXT,
    ast_node_name TEXT,
    ast_depth INTEGER,
    embedding BLOB NOT NULL,
    model TEXT NOT NULL,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);
"""

_CHUNKS_REQUIRED_COLUMNS = frozenset(
    {
        "id",
        "file_id",
        "chunk_index",
        "start_offset",
        "end_offset",
        "chunk_type",
        "ast_node_type",
        "ast_node_name",
        "ast_depth",
        "embedding",
        "model",
    }
)

# Sliding windows are in **tiktoken token indices** (stored in start_offset / end_offset).
CHUNK_MAX_TOKENS = 512
CHUNK_OVERLAP_TOKENS = 64

_EMBED_HTTP_TIMEOUT_S = 120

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


def vipr_db_path(work_dir: Path) -> Path:
    return vipr_dir(work_dir) / FILES_DB_NAME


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


def _tiktoken_encoding() -> tiktoken.Encoding:
    """Prefer ``o200k_base`` (GPT-4o); fall back to ``cl100k_base``."""
    for name in ("o200k_base", "cl100k_base"):
        try:
            return tiktoken.get_encoding(name)
        except KeyError:
            continue
    msg = "tiktoken missing o200k_base and cl100k_base encodings"
    raise RuntimeError(msg)


def _decode_token_span(
    encoding: tiktoken.Encoding,
    full_text: str,
    start_tok: int,
    end_tok: int,
    *,
    max_chars: int,
) -> str:
    """Decode ``full_text``[token ``start_tok``:``end_tok``], clamped to file bounds."""
    tokens = encoding.encode(full_text)
    n = len(tokens)
    st = max(0, min(int(start_tok), n))
    en = max(st, min(int(end_tok), n))
    if st >= en:
        return ""
    out = encoding.decode(tokens[st:en])
    if len(out) > max_chars:
        half = max_chars // 2
        out = (
            f"{out[:half]}\n... [truncated — {len(out)} chars in chunk] ...\n{out[-half:]}"
        )
    return out


def fetch_chunks_for_paths(
    work_dir: Path,
    paths: Sequence[str],
    *,
    chunk_type: str | None = None,
    max_chunks: int = 60,
    max_text_per_chunk: int = 6000,
) -> dict[str, Any]:
    """
    Return indexed chunk rows plus **reconstructed text** from disk using tiktoken spans.

    Keys: ``chunks`` (list of dicts), ``not_indexed`` (paths with no ``files`` row),
    ``notes`` (human hints). Chunk dicts include ``path``, ``chunk_index``, offsets,
    ``chunk_type``, optional AST fields, ``model``, and ``text``. Omits embedding BLOB.

    If a file changed on disk since the last vipr sync, token spans may not match the
    current file length; decoded ``text`` may be empty or partial.
    """
    work_dir = work_dir.resolve()
    capped = max(1, min(int(max_chunks), 200))

    seen: set[str] = set()
    norm_paths: list[str] = []
    for raw in paths:
        p = str(raw).replace("\\", "/").strip().lstrip("./")
        if not p or p in seen:
            continue
        seen.add(p)
        norm_paths.append(p)

    result: dict[str, Any] = {
        "chunks": [],
        "not_indexed": [],
        "notes": [],
    }
    db_path = vipr_db_path(work_dir)
    if not db_path.is_file():
        result["notes"].append(
            "No vipr index (.vipr/files.db). Sync the workspace index before using get_chunks.",
        )
        return result
    if not norm_paths:
        result["notes"].append("No file paths after normalization.")
        return result

    encoding = _tiktoken_encoding()
    placeholders = ",".join("?" * len(norm_paths))
    file_params: list[str] = list(norm_paths)

    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            f"SELECT path FROM files WHERE path IN ({placeholders})",
            file_params,
        )
        have_files = {row[0] for row in cur.fetchall()}
        for p in norm_paths:
            if p not in have_files:
                result["not_indexed"].append(p)

        sql_parts = [
            "SELECT f.path, f.id, c.id, c.chunk_index, c.start_offset, c.end_offset,",
            "       c.chunk_type, c.ast_node_type, c.ast_node_name, c.ast_depth, c.model",
            "FROM chunks c",
            "JOIN files f ON f.id = c.file_id",
            f"WHERE f.path IN ({placeholders})",
        ]
        params: list[Any] = list(norm_paths)
        if chunk_type:
            sql_parts.append("AND c.chunk_type = ?")
            params.append(str(chunk_type))
        sql_parts.append("ORDER BY f.path, c.chunk_index")
        sql_parts.append("LIMIT ?")
        params.append(capped)
        cur = conn.execute("\n".join(sql_parts), params)
        rows = cur.fetchall()

    text_cache: dict[str, str] = {}
    chunks_out: list[dict[str, Any]] = []
    for row in rows:
        (
            path,
            file_id,
            chunk_id,
            chunk_index,
            start_off,
            end_off,
            ctype,
            ast_t,
            ast_n,
            ast_d,
            model,
        ) = row
        fp = work_dir / path
        if path not in text_cache:
            try:
                text_cache[path] = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text_cache[path] = ""
        full = text_cache[path]
        text = _decode_token_span(
            encoding,
            full,
            int(start_off),
            int(end_off),
            max_chars=max_text_per_chunk,
        )
        chunks_out.append(
            {
                "chunk_id": int(chunk_id),
                "file_id": int(file_id),
                "path": path,
                "chunk_index": int(chunk_index),
                "start_offset": int(start_off),
                "end_offset": int(end_off),
                "chunk_type": str(ctype),
                "ast_node_type": ast_t,
                "ast_node_name": ast_n,
                "ast_depth": ast_d,
                "model": str(model),
                "text": text,
            }
        )

    result["chunks"] = chunks_out
    if not chunks_out and not result["not_indexed"]:
        result["notes"].append(
            "No chunk rows for the given paths (files may be indexed but have no embeddings yet).",
        )
    return result


def _normalize_repo_rel_path(raw: object) -> str:
    return str(raw).replace("\\", "/").strip().lstrip("./")


def fetch_context_chunk_snippets(
    work_dir: Path,
    specs: Sequence[dict[str, Any]],
    *,
    max_text_per_chunk: int = 4000,
) -> list[dict[str, Any]]:
    """
    Resolve ``(path, chunk_index)`` pairs against the vipr ``chunks`` table plus on-disk text.

    Each item has ``path``, ``chunk_index``, and either ``text`` (plus optional metadata) or
    ``error`` (short machine string: ``no_vipr_index``, ``empty_path``, ``chunk_not_found``).
    """
    work_dir = work_dir.resolve()
    db_path = vipr_db_path(work_dir)
    out: list[dict[str, Any]] = []

    if not specs:
        return out

    if not db_path.is_file():
        for spec in specs:
            if not isinstance(spec, dict):
                continue
            path = _normalize_repo_rel_path(spec.get("path", ""))
            try:
                idx = int(spec.get("chunk_index", 0))
            except (TypeError, ValueError):
                idx = 0
            out.append({"path": path or "(invalid)", "chunk_index": idx, "error": "no_vipr_index"})
        return out

    encoding = _tiktoken_encoding()

    with sqlite3.connect(db_path) as conn:
        for spec in specs:
            if not isinstance(spec, dict):
                continue
            path = _normalize_repo_rel_path(spec.get("path", ""))
            try:
                idx = int(spec.get("chunk_index", 0))
            except (TypeError, ValueError):
                idx = 0
            if idx < 0:
                idx = 0
            if not path:
                out.append({"path": "", "chunk_index": idx, "error": "empty_path"})
                continue
            cur = conn.execute(
                """
                SELECT c.chunk_index, c.start_offset, c.end_offset, c.chunk_type,
                       c.ast_node_type, c.ast_node_name, c.ast_depth, c.model
                FROM chunks c
                JOIN files f ON f.id = c.file_id
                WHERE f.path = ? AND c.chunk_index = ?
                """,
                (path, idx),
            )
            row = cur.fetchone()
            if row is None:
                out.append({"path": path, "chunk_index": idx, "error": "chunk_not_found"})
                continue
            (
                _cidx,
                start_off,
                end_off,
                ctype,
                ast_t,
                ast_n,
                ast_d,
                model,
            ) = row
            fp = work_dir / path
            try:
                full = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                full = ""
            text = _decode_token_span(
                encoding,
                full,
                int(start_off),
                int(end_off),
                max_chars=max_text_per_chunk,
            )
            out.append(
                {
                    "path": path,
                    "chunk_index": int(idx),
                    "chunk_type": str(ctype),
                    "ast_node_type": ast_t,
                    "ast_node_name": ast_n,
                    "ast_depth": ast_d,
                    "model": str(model),
                    "text": text,
                }
            )
    return out


def _embedding_blob_to_vector(blob: bytes) -> array.array:
    """Decode float32 BLOB from the chunks table into a mutable float array."""
    arr = array.array("f")
    arr.frombytes(blob)
    return arr


def _cosine_similarity(query: list[float], candidate: array.array) -> float:
    """Cosine similarity in ``[-1, 1]``; ``-inf`` if dimensions differ."""
    if len(query) != len(candidate):
        return float("-inf")
    dot = 0.0
    nq = 0.0
    nc = 0.0
    for i, qv in enumerate(query):
        cv = candidate[i]
        dot += qv * cv
        nq += qv * qv
        nc += cv * cv
    if nq == 0.0 or nc == 0.0:
        return 0.0
    return dot / (math.sqrt(nq) * math.sqrt(nc))


def vector_search_indexed_chunks(
    work_dir: Path,
    query: str,
    *,
    top_k: int = 10,
    file_ids: Sequence[int] | None = None,
    max_text_per_chunk: int = 4000,
    max_rows_scan: int = 12000,
) -> dict[str, Any]:
    """
    Embed *query* with the configured embedding model, score all indexed chunks by cosine
    similarity to stored float32 embeddings, and return the top matches with decoded **text**.

    If more than *max_rows_scan* chunks match the filter and no ``file_ids`` filter is given,
    returns no matches and a note asking to narrow with ``file_ids`` (from ``get_chunks``).
    """
    work_dir = work_dir.resolve()
    result: dict[str, Any] = {"matches": [], "notes": []}
    q = str(query).strip()
    if not q:
        result["notes"].append("Empty query.")
        return result

    db_path = vipr_db_path(work_dir)
    if not db_path.is_file():
        result["notes"].append(
            "No vipr index (.vipr/files.db). Sync the workspace before vector_search.",
        )
        return result

    top_k = max(1, min(int(top_k), 100))
    max_rows_scan = max(100, min(int(max_rows_scan), 50_000))

    fid_list: list[int] = []
    if file_ids is not None:
        seen: set[int] = set()
        for x in file_ids:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0 and n not in seen:
                seen.add(n)
                fid_list.append(n)
        if not fid_list:
            result["notes"].append("file_ids was non-empty but no valid positive integers.")
            return result

    where_sql = ""
    count_params: list[Any] = []
    if fid_list:
        ph = ",".join("?" * len(fid_list))
        where_sql = f"WHERE c.file_id IN ({ph})"
        count_params = list(fid_list)

    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(f"SELECT COUNT(*) FROM chunks c {where_sql}", count_params)
        total = int(cur.fetchone()[0])
    if total == 0:
        result["notes"].append("No indexed chunks match the filter.")
        return result
    if total > max_rows_scan:
        result["notes"].append(
            f"Too many chunks ({total}) to scan (limit {max_rows_scan}). "
            "Narrow with file_ids (see get_chunks: each chunk lists file_id).",
        )
        return result

    try:
        query_vec = _ollama_embed_text(q)
    except (OSError, TypeError, ValueError, requests.RequestException) as exc:
        result["notes"].append(f"Embedding request failed: {exc}")
        return result

    select_sql = (
        "SELECT c.id, c.file_id, f.path, c.chunk_index, c.start_offset, c.end_offset, "
        "c.chunk_type, c.ast_node_type, c.ast_node_name, c.ast_depth, c.model, c.embedding "
        "FROM chunks c JOIN files f ON f.id = c.file_id "
        f"{where_sql}"
    )
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(select_sql, count_params)
        rows = cur.fetchall()

    encoding = _tiktoken_encoding()
    text_cache: dict[str, str] = {}
    scored: list[tuple[float, tuple[Any, ...]]] = []
    dim_mismatch = 0
    for row in rows:
        emb_blob = row[-1]
        cand = _embedding_blob_to_vector(emb_blob)
        sim = _cosine_similarity(query_vec, cand)
        if sim == float("-inf"):
            dim_mismatch += 1
            continue
        scored.append((sim, row))

    if dim_mismatch:
        result["notes"].append(
            f"Skipped {dim_mismatch} chunk(s) whose embedding size does not match the query model.",
        )

    scored.sort(key=lambda t: t[0], reverse=True)
    top = scored[:top_k]

    for sim, row in top:
        (
            chunk_id,
            file_id,
            path,
            chunk_index,
            start_off,
            end_off,
            ctype,
            ast_t,
            ast_n,
            ast_d,
            model,
        ) = row[:-1]
        if path not in text_cache:
            fp = work_dir / path
            try:
                text_cache[path] = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text_cache[path] = ""
        full = text_cache[path]
        text = _decode_token_span(
            encoding,
            full,
            int(start_off),
            int(end_off),
            max_chars=max_text_per_chunk,
        )
        result["matches"].append(
            {
                "chunk_id": int(chunk_id),
                "file_id": int(file_id),
                "path": path,
                "chunk_index": int(chunk_index),
                "start_offset": int(start_off),
                "end_offset": int(end_off),
                "chunk_type": str(ctype),
                "ast_node_type": ast_t,
                "ast_node_name": ast_n,
                "ast_depth": ast_d,
                "model": str(model),
                "similarity": float(sim),
                "text": text,
            }
        )

    return result


def _embedding_vector_to_blob(vec: list[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _ollama_embed_text(prompt: str) -> list[float]:
    url = f"{config.OLLAMA_URL.rstrip('/')}/api/embeddings"
    payload = {"model": config.EMBED_MODEL, "prompt": prompt}
    r = requests.post(url, json=payload, timeout=_EMBED_HTTP_TIMEOUT_S)
    r.raise_for_status()
    data = r.json()
    emb = data.get("embedding")
    if not isinstance(emb, list):
        msg = f"embeddings response missing list: {json.dumps(data)[:500]}"
        raise TypeError(msg)
    return [float(x) for x in emb]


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


def _files_table_schema_ok(conn: sqlite3.Connection) -> bool:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='files'",
    )
    if not cur.fetchone():
        return False
    cols = {row[1] for row in conn.execute("PRAGMA table_info(files)")}
    return _FILES_REQUIRED_COLUMNS.issubset(cols)


def _ensure_files_table(conn: sqlite3.Connection) -> None:
    if not _files_table_schema_ok(conn):
        conn.execute("DROP TABLE IF EXISTS chunks")
        conn.execute("DROP TABLE IF EXISTS files")
        log.info("vipr index: recreated files table (schema upgrade or first run)")
    conn.executescript(_FILES_TABLE_SQL)


def _chunks_table_schema_ok(conn: sqlite3.Connection) -> bool:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='chunks'",
    )
    if not cur.fetchone():
        return False
    cols = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
    return _CHUNKS_REQUIRED_COLUMNS.issubset(cols)


def _ensure_chunks_table(conn: sqlite3.Connection) -> None:
    if not _chunks_table_schema_ok(conn):
        conn.execute("DROP TABLE IF EXISTS chunks")
        log.info("vipr index: recreated chunks table (schema upgrade or first run)")
    conn.executescript(_CHUNKS_TABLE_SQL)


def _remove_legacy_json(vdir: Path) -> None:
    legacy = vdir / "files.json"
    if legacy.is_file():
        try:
            legacy.unlink()
            log.info("Removed legacy %s", legacy.name)
        except OSError as exc:
            log.warning("Could not remove legacy files.json: %s", exc)


def _delete_stale_paths(conn: sqlite3.Connection, keep: set[str]) -> int:
    cur = conn.execute("SELECT path FROM files")
    existing = {row[0] for row in cur.fetchall()}
    stale = existing - keep
    if not stale:
        return 0
    chunk = 400
    removed = 0
    stale_list = list(stale)
    for i in range(0, len(stale_list), chunk):
        part = stale_list[i : i + chunk]
        q = ",".join("?" * len(part))
        conn.execute(f"DELETE FROM files WHERE path IN ({q})", part)
        removed += len(part)
    return removed


def sync_vipr_file_index(work_dir: Path) -> dict[str, int | str]:
    """
    Ensure ``.vipr/`` exists, create ``files`` / ``chunks`` tables if needed, upsert indexed files,
    and refresh ``chunks`` + embeddings when a file's hash changes.

    Removes DB rows for paths no longer present on disk. Drops legacy ``files.json`` if found.
    """
    work_dir = work_dir.resolve()
    vdir = vipr_dir(work_dir)
    vdir.mkdir(parents=True, exist_ok=True)
    _remove_legacy_json(vdir)

    db_path = vipr_db_path(work_dir)
    paths = list_indexed_paths(work_dir)
    current_set = set(paths)

    upsert_sql = """INSERT INTO files (path, hash, size, mtime, token_count)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(path) DO UPDATE SET
    hash = excluded.hash,
    size = excluded.size,
    mtime = excluded.mtime,
    token_count = COALESCE(excluded.token_count, files.token_count),
    last_indexed = CURRENT_TIMESTAMP"""

    insert_chunk_sql = """
    INSERT INTO chunks (
        file_id, chunk_index, start_offset, end_offset,
        chunk_type, ast_node_type, ast_node_name, ast_depth,
        embedding, model
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """

    model_name = config.EMBED_MODEL
    encoding = _tiktoken_encoding()

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _ensure_files_table(conn)
        _ensure_chunks_table(conn)

        cur = conn.execute("SELECT path, hash FROM files")
        previous_hashes = {row[0]: row[1] for row in cur.fetchall()}

        updated = 0
        unchanged = 0
        written = 0
        embed_failed = 0
        for rel in paths:
            fp = work_dir / rel
            if not fp.is_file():
                continue
            try:
                st = fp.stat()
                digest = _sha256_file(fp)
            except OSError:
                log.warning("vipr index: could not read %s — skipping", rel)
                continue
            old_h = previous_hashes.get(rel)
            if old_h == digest:
                unchanged += 1
                conn.execute(
                    upsert_sql,
                    (rel, digest, int(st.st_size), float(st.st_mtime), None),
                )
                conn.commit()
                written += 1
                continue

            updated += 1
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                log.warning("vipr index: could not read text %s — skipping", rel)
                continue

            token_count = len(encoding.encode(text))
            chunk_specs = build_chunk_specs(
                rel,
                encoding,
                text,
                CHUNK_MAX_TOKENS,
                CHUNK_OVERLAP_TOKENS,
            )
            assign_chunk_indices(chunk_specs)
            vectors: list[list[float]] = []
            try:
                for spec in chunk_specs:
                    vectors.append(_ollama_embed_text(str(spec["text"])))
            except (OSError, TypeError, ValueError, requests.RequestException) as exc:
                embed_failed += 1
                log.warning("vipr index: embeddings failed for %s — %s", rel, exc)
                try:
                    row = conn.execute(
                        "SELECT id FROM files WHERE path = ?",
                        (rel,),
                    ).fetchone()
                    if row is not None:
                        conn.execute("DELETE FROM chunks WHERE file_id = ?", (row[0],))
                    conn.commit()
                except sqlite3.Error:
                    log.debug("vipr index: chunk cleanup after embed failure", exc_info=True)
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
                continue

            try:
                conn.execute(
                    upsert_sql,
                    (
                        rel,
                        digest,
                        int(st.st_size),
                        float(st.st_mtime),
                        token_count,
                    ),
                )
                fid_row = conn.execute(
                    "SELECT id FROM files WHERE path = ?",
                    (rel,),
                ).fetchone()
                if fid_row is None:
                    conn.rollback()
                    log.warning("vipr index: missing file row after upsert for %s", rel)
                    continue
                file_id = int(fid_row[0])
                conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
                for spec, vec in zip(chunk_specs, vectors, strict=True):
                    blob = _embedding_vector_to_blob(vec)
                    depth = spec.get("ast_depth")
                    conn.execute(
                        insert_chunk_sql,
                        (
                            file_id,
                            int(spec["chunk_index"]),
                            int(spec["start_token"]),
                            int(spec["end_token"]),
                            str(spec["chunk_type"]),
                            spec.get("ast_node_type"),
                            spec.get("ast_node_name"),
                            int(depth) if depth is not None else None,
                            blob,
                            model_name,
                        ),
                    )
                conn.commit()
            except sqlite3.Error:
                conn.rollback()
                log.warning("vipr index: DB write failed for %s", rel, exc_info=True)
                continue

            written += 1

        removed = _delete_stale_paths(conn, current_set)

        log.info(
            "vipr index: %d file(s) → %s (%d hash changed/new, %d unchanged, "
            "%d embed failure(s), %d row(s) removed)",
            written,
            db_path.relative_to(work_dir),
            updated,
            unchanged,
            embed_failed,
            removed,
        )
        return {
            "total": written,
            "hash_updated": updated,
            "hash_unchanged": unchanged,
            "embed_failed": embed_failed,
            "removed_stale_paths": removed,
            "db_path": str(db_path),
        }
