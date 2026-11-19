"""Chunk builders for vipr indexing."""

import unittest

import tiktoken

from orchestrator.chunking import (
    CHUNK_TYPE_AST,
    CHUNK_TYPE_LINEAR,
    CHUNK_TYPE_MARKDOWN,
    assign_chunk_indices,
    build_chunk_specs,
)


def _enc() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


class TestBuildChunkSpecs(unittest.TestCase):
    def test_markdown_uses_markdown_type(self) -> None:
        enc = _enc()
        text = "# Title\n\n" + ("paragraph " * 200)
        specs = build_chunk_specs("doc.md", enc, text, 64, 8)
        assign_chunk_indices(specs)
        assert specs
        assert all(s["chunk_type"] == CHUNK_TYPE_MARKDOWN for s in specs)

    def test_plain_text_linear(self) -> None:
        enc = _enc()
        text = "hello world\n" * 50
        specs = build_chunk_specs("x.txt", enc, text, 32, 4)
        assign_chunk_indices(specs)
        assert all(s["chunk_type"] == CHUNK_TYPE_LINEAR for s in specs)
        assert all(s.get("ast_node_type") is None for s in specs)

    def test_python_ast_chunks_and_gaps(self) -> None:
        enc = _enc()
        text = (
            '"""mod doc."""\n'
            "import os\n\n"
            "X = 1\n\n"
            "def foo():\n"
            '    """d."""\n'
            "    return 1\n\n"
            "class C:\n"
            "    def m(self):\n"
            "        return 2\n"
        )
        specs = build_chunk_specs("mod.py", enc, text, 64, 8)
        assign_chunk_indices(specs)
        types = {s["chunk_type"] for s in specs}
        assert CHUNK_TYPE_AST in types
        assert CHUNK_TYPE_LINEAR in types
        ast_rows = [s for s in specs if s["chunk_type"] == CHUNK_TYPE_AST]
        names = {s.get("ast_node_name") for s in ast_rows}
        assert "foo" in names
        assert "C" in names
        assert "m" in names

    def test_python_syntax_error_falls_back_linear(self) -> None:
        enc = _enc()
        specs = build_chunk_specs("bad.py", enc, "def x(\n", 32, 4)
        assign_chunk_indices(specs)
        assert specs
        assert all(s["chunk_type"] == CHUNK_TYPE_LINEAR for s in specs)
