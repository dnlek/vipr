"""Vector search over the indexed chunks in ``.vipr/files.db``."""

from __future__ import annotations

import array
import math
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import requests

from .vipr_state import (
    _decode_token_span,
    _ollama_embed_text,
    _tiktoken_encoding,
    vipr_db_path,
)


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
