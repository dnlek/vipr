"""Implement tool: read vipr chunk text for ``path`` + ``chunk_index`` (planner context_chunks)."""

from pathlib import Path

from orchestrator.tools._constants import GET_CHUNK_TEXT_MAX_BATCH, GET_CHUNK_TEXT_MAX_CHARS
from orchestrator.vipr_state import fetch_context_chunk_snippets


def _specs_from_args(args: dict) -> tuple[list[dict[str, object]], str | None]:
    """Return ``(specs, error_message)``."""
    raw = args.get("chunks")
    if isinstance(raw, list) and raw:
        if len(raw) > GET_CHUNK_TEXT_MAX_BATCH:
            return [], f"Error: at most {GET_CHUNK_TEXT_MAX_BATCH} chunks per call"
        out: list[dict[str, object]] = []
        for i, item in enumerate(raw):
            if not isinstance(item, dict):
                return [], f"Error: chunks[{i}] must be an object with path and chunk_index"
            p = item.get("path")
            if not p or not str(p).strip():
                return [], f"Error: chunks[{i}].path is required"
            try:
                ci = int(item.get("chunk_index", 0))
            except (TypeError, ValueError):
                return [], f"Error: chunks[{i}].chunk_index must be an integer"
            out.append({"path": str(p).strip(), "chunk_index": ci})
        return out, None

    path = args.get("path")
    if path is None or not str(path).strip():
        return [], 'Error: provide "path" and "chunk_index", or a non-empty "chunks" list'
    try:
        chunk_index = int(args.get("chunk_index", 0))
    except (TypeError, ValueError):
        return [], 'Error: "chunk_index" must be an integer'
    return [{"path": str(path).strip(), "chunk_index": chunk_index}], None


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    specs, err = _specs_from_args(args)
    if err:
        return err

    snippets = fetch_context_chunk_snippets(
        work_dir,
        specs,
        max_text_per_chunk=GET_CHUNK_TEXT_MAX_CHARS,
    )
    blocks: list[str] = []
    for sn in snippets:
        p = sn.get("path", "")
        ci = sn.get("chunk_index", 0)
        if sn.get("error"):
            blocks.append(f"=== {p} [chunk_index={ci}] ===\nError: {sn['error']}")
            continue
        meta: list[str] = []
        if sn.get("chunk_type"):
            meta.append(f"chunk_type={sn['chunk_type']}")
        if sn.get("ast_node_type"):
            meta.append(f"ast={sn['ast_node_type']}")
        if sn.get("ast_node_name"):
            meta.append(f"name={sn['ast_node_name']}")
        head = f"=== {p} [chunk_index={ci}"
        if meta:
            head += ", " + ", ".join(meta)
        head += "] ===\n"
        blocks.append(head + (sn.get("text") or ""))

    return "\n\n".join(blocks) if blocks else "Error: no chunk specs resolved"


ENTRY = {
    "description": (
        "Load text for one or more vipr index chunks by path + chunk_index (same as planner "
        "context_chunks); use before edits when the prompt references chunk indices only"
    ),
    "params": {
        "path": '(with chunk_index) single chunk, or use "chunks" instead',
        "chunk_index": "integer index for that path in the vipr chunks table (default 0)",
        "chunks": f'optional list of {{"path", "chunk_index"}} (max {GET_CHUNK_TEXT_MAX_BATCH})',
    },
    "handler": run,
}
