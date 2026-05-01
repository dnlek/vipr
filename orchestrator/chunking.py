"""
File-type-aware chunk builders for vipr indexing.

``start_offset`` / ``end_offset`` are always **tiktoken token indices** into the full file text.
``chunk_type`` records the strategy (``linear``, ``ast``, ``markdown``, …).
"""

from __future__ import annotations

import ast
import logging

import tiktoken

log = logging.getLogger(__name__)

CHUNK_TYPE_LINEAR = "linear"
CHUNK_TYPE_AST = "ast"
CHUNK_TYPE_MARKDOWN = "markdown"


def _token_windows(
    encoding: tiktoken.Encoding,
    text: str,
    max_tokens: int,
    overlap: int,
) -> list[dict[str, int | str]]:
    """Sliding token windows; ``start_token`` / ``end_token`` relative to *text* (base 0)."""
    tokens = encoding.encode(text)
    n = len(tokens)
    if n == 0:
        return []
    out: list[dict[str, int | str]] = []
    idx = 0
    start = 0
    while start < n:
        end = min(start + max_tokens, n)
        piece = tokens[start:end]
        chunk_text = encoding.decode(piece)
        out.append(
            {
                "chunk_index": idx,
                "start_token": start,
                "end_token": end,
                "text": chunk_text,
            }
        )
        idx += 1
        if end >= n:
            break
        next_start = end - overlap
        if next_start <= start:
            next_start = start + 1
        start = next_start
    return out


def _linear_specs(
    encoding: tiktoken.Encoding,
    text: str,
    max_tokens: int,
    overlap: int,
    *,
    chunk_type: str,
    base_token: int = 0,
) -> list[dict[str, int | str | None]]:
    specs: list[dict[str, int | str | None]] = []
    for w in _token_windows(encoding, text, max_tokens, overlap):
        specs.append(
            {
                "text": w["text"],
                "start_token": base_token + int(w["start_token"]),
                "end_token": base_token + int(w["end_token"]),
                "chunk_type": chunk_type,
                "ast_node_type": None,
                "ast_node_name": None,
                "ast_depth": None,
            }
        )
    return specs


def _byte_span_for_node(text: str, node: ast.AST) -> tuple[int, int] | None:
    if (
        node.lineno is None
        or node.end_lineno is None
        or node.col_offset is None
        or node.end_col_offset is None
    ):
        return None
    lines = text.splitlines(keepends=True)
    if node.lineno < 1 or node.end_lineno > len(lines):
        return None
    line_lens = [len(line) for line in lines]
    start_line_off = sum(line_lens[: node.lineno - 1])
    end_line_off = sum(line_lens[: node.end_lineno - 1])
    start = start_line_off + node.col_offset
    end = end_line_off + node.end_col_offset
    if start < 0 or end > len(text) or start > end:
        return None
    return start, end


def _token_span_for_byte_range(
    encoding: tiktoken.Encoding,
    text: str,
    b0: int,
    b1: int,
) -> tuple[int, int]:
    prefix = text[:b0]
    segment = text[b0:b1]
    start_tok = len(encoding.encode(prefix))
    end_tok = start_tok + len(encoding.encode(segment))
    return start_tok, end_tok


def _python_ast_def_specs(
    encoding: tiktoken.Encoding,
    text: str,
) -> list[dict[str, int | str | None]] | None:
    """
    One chunk per ``FunctionDef``, ``AsyncFunctionDef``, and ``ClassDef`` (including nested),
    using ``ast.get_source_segment``. Returns ``None`` if the file is not valid Python syntax.
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None

    out: list[dict[str, int | str | None]] = []

    def visit(node: ast.AST, depth: int) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            seg = ast.get_source_segment(text, node, padded=False)
            if seg is None or not seg.strip():
                return
            span = _byte_span_for_node(text, node)
            if span is None:
                return
            b0, b1 = span
            start_tok, end_tok = _token_span_for_byte_range(encoding, text, b0, b1)
            name = getattr(node, "name", "") or ""
            out.append(
                {
                    "text": seg,
                    "start_token": start_tok,
                    "end_token": end_tok,
                    "chunk_type": CHUNK_TYPE_AST,
                    "ast_node_type": type(node).__name__,
                    "ast_node_name": name,
                    "ast_depth": depth,
                    "byte_start": b0,
                    "byte_end": b1,
                }
            )
            for child in getattr(node, "body", ()):
                visit(child, depth + 1)
        elif isinstance(node, ast.Module):
            for child in node.body:
                visit(child, 0)

    visit(tree, 0)
    if not out:
        return []
    out.sort(key=lambda s: (int(s["start_token"]), int(s["end_token"])))
    return out


def _fill_byte_gaps_with_linear(
    encoding: tiktoken.Encoding,
    full_text: str,
    covered: list[tuple[int, int]],
    max_tokens: int,
    overlap: int,
    chunk_type: str,
) -> list[dict[str, int | str | None]]:
    """Add ``chunk_type`` linear windows for byte ranges not covered by ``covered`` intervals."""
    n = len(full_text)
    if not covered:
        return _linear_specs(encoding, full_text, max_tokens, overlap, chunk_type=chunk_type)

    merged: list[tuple[int, int]] = []
    for a, b in sorted(covered):
        if not merged or a > merged[-1][1]:
            merged.append((a, b))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))

    specs: list[dict[str, int | str | None]] = []
    cursor = 0
    for a, b in merged:
        if cursor < a:
            slice_ = full_text[cursor:a]
            base = len(encoding.encode(full_text[:cursor]))
            specs.extend(
                _linear_specs(
                    encoding,
                    slice_,
                    max_tokens,
                    overlap,
                    chunk_type=chunk_type,
                    base_token=base,
                )
            )
        cursor = max(cursor, b)
    if cursor < n:
        slice_ = full_text[cursor:n]
        base = len(encoding.encode(full_text[:cursor]))
        specs.extend(
            _linear_specs(
                encoding,
                slice_,
                max_tokens,
                overlap,
                chunk_type=chunk_type,
                base_token=base,
            )
        )
    return specs


def build_chunk_specs(
    rel_path: str,
    encoding: tiktoken.Encoding,
    text: str,
    max_tokens: int,
    overlap: int,
) -> list[dict[str, int | str | None]]:
    """
    Build chunk specs for *text* (full file) using the path's extension / content.

    Python (``.py``): AST chunks for defs/classes plus ``linear`` (or ``markdown``) gaps.
    Markdown (``.md``): sliding windows with ``chunk_type=markdown``.
    Other: sliding windows with ``chunk_type=linear``.
    """
    rel = rel_path.replace("\\", "/")
    lower = rel.lower()

    if lower.endswith(".py"):
        ast_specs = _python_ast_def_specs(encoding, text)
        if ast_specs is None:
            log.debug("chunking: %s — syntax error, using linear fallback", rel)
            return _linear_specs(encoding, text, max_tokens, overlap, chunk_type=CHUNK_TYPE_LINEAR)

        covered_spans = [(int(s["byte_start"]), int(s["byte_end"])) for s in ast_specs]
        gap_specs = _fill_byte_gaps_with_linear(
            encoding,
            text,
            covered_spans,
            max_tokens,
            overlap,
            CHUNK_TYPE_LINEAR,
        )
        for s in ast_specs:
            s.pop("byte_start", None)
            s.pop("byte_end", None)
        combined = ast_specs + gap_specs
        combined.sort(key=lambda s: (int(s["start_token"]), int(s["end_token"])))
        return combined

    ct = CHUNK_TYPE_MARKDOWN if lower.endswith(".md") else CHUNK_TYPE_LINEAR
    return _linear_specs(encoding, text, max_tokens, overlap, chunk_type=ct)


def assign_chunk_indices(specs: list[dict[str, int | str | None]]) -> None:
    for i, s in enumerate(specs):
        s["chunk_index"] = i
