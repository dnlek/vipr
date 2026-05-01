"""Planner tool: return indexed chunk text + metadata for paths (vipr DB + tiktoken spans)."""

import json
from pathlib import Path

from orchestrator.tools._constants import (
    GET_CHUNKS_DEFAULT_MAX,
    GET_CHUNKS_HARD_MAX,
    GET_CHUNKS_MAX_TEXT_PER_CHUNK,
)
from orchestrator.vipr_state import fetch_chunks_for_paths

_ALLOWED_CHUNK_TYPES = frozenset({"linear", "ast", "markdown"})


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    paths = args.get("paths")
    if paths is None and args.get("path"):
        paths = [args["path"]]
    if not isinstance(paths, list) or not paths:
        return 'Error: provide "paths" as a non-empty list of repo-relative file paths'

    raw_ct = args.get("chunk_type")
    chunk_type: str | None = None
    if raw_ct is not None and str(raw_ct).strip():
        chunk_type = str(raw_ct).strip()
        if chunk_type not in _ALLOWED_CHUNK_TYPES:
            return (
                "Error: chunk_type must be one of "
                + ", ".join(sorted(_ALLOWED_CHUNK_TYPES))
                + ", or omitted"
            )

    raw_max = args.get("max_chunks", GET_CHUNKS_DEFAULT_MAX)
    try:
        max_chunks = int(raw_max)
    except (TypeError, ValueError):
        max_chunks = GET_CHUNKS_DEFAULT_MAX
    max_chunks = max(1, min(max_chunks, GET_CHUNKS_HARD_MAX))

    payload = fetch_chunks_for_paths(
        work_dir,
        paths,
        chunk_type=chunk_type,
        max_chunks=max_chunks,
        max_text_per_chunk=GET_CHUNKS_MAX_TEXT_PER_CHUNK,
    )
    return json.dumps(payload, ensure_ascii=False, indent=2)


ENTRY = {
    "description": (
        "Semantic slices from the vipr index: chunk text + metadata (AST names, chunk_type) "
        "for repo paths — use before reading full files"
    ),
    "params": {
        "paths": "list of repo-relative paths (indexed in .vipr/files.db)",
        "chunk_type": "(optional) 'ast', 'linear', or 'markdown' — omit for all types",
        "max_chunks": f"(optional) max rows total, default {GET_CHUNKS_DEFAULT_MAX}, "
        f"cap {GET_CHUNKS_HARD_MAX}",
    },
    "handler": run,
}
