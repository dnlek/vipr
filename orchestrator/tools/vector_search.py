"""Planner tool: cosine similarity over stored chunk embeddings (vipr index)."""

import json
from pathlib import Path

from orchestrator.tools._constants import (
    VECTOR_SEARCH_DEFAULT_TOP_K,
    VECTOR_SEARCH_MAX_ROWS_SCAN,
    VECTOR_SEARCH_MAX_TEXT_PER_CHUNK,
    VECTOR_SEARCH_MAX_TOP_K,
)
from orchestrator.vector_index import vector_search_indexed_chunks


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    raw_q = args.get("query")
    if raw_q is None or not str(raw_q).strip():
        return 'Error: provide non-empty "query" text'

    raw_top = args.get("top_k", VECTOR_SEARCH_DEFAULT_TOP_K)
    try:
        top_k = int(raw_top)
    except (TypeError, ValueError):
        top_k = VECTOR_SEARCH_DEFAULT_TOP_K
    top_k = max(1, min(top_k, VECTOR_SEARCH_MAX_TOP_K))

    file_ids = args.get("file_ids")
    fid_arg: list[int] | None = None
    if file_ids is not None:
        if not isinstance(file_ids, list):
            return 'Error: "file_ids" must be a list of integers or omitted'
        fid_arg = []
        for x in file_ids:
            try:
                fid_arg.append(int(x))
            except (TypeError, ValueError):
                return f'Error: invalid file_ids entry (expected int): {x!r}'
        if not fid_arg:
            fid_arg = None

    payload = vector_search_indexed_chunks(
        work_dir,
        str(raw_q).strip(),
        top_k=top_k,
        file_ids=fid_arg,
        max_text_per_chunk=VECTOR_SEARCH_MAX_TEXT_PER_CHUNK,
        max_rows_scan=VECTOR_SEARCH_MAX_ROWS_SCAN,
    )
    return json.dumps(payload, ensure_ascii=False, indent=2)


ENTRY = {
    "description": (
        "Semantic search over indexed embeddings: returns chunk_id, path, metadata, similarity, "
        "and text — use to find related code/tests without reading the whole repo"
    ),
    "params": {
        "query": "natural language or code fragment to embed and match",
        "top_k": f"(optional) number of hits, default {VECTOR_SEARCH_DEFAULT_TOP_K}, "
        f"max {VECTOR_SEARCH_MAX_TOP_K}",
        "file_ids": "(optional) list of files.id integers to restrict search (from get_chunks)",
    },
    "handler": run,
}
