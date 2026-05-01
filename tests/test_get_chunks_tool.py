"""get_chunks tool and fetch_chunks_for_paths."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.tools.dispatch import execute_tool
from orchestrator.vipr_state import fetch_chunks_for_paths, sync_vipr_file_index


def _fake_embeddings_post(*_a, **_kw):
    class Resp:
        ok = True

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"embedding": [0.1, 0.2, 0.3]}

    return Resp()


class TestGetChunksTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._patcher = mock.patch(
            "orchestrator.vipr_state.requests.post",
            side_effect=_fake_embeddings_post,
        )
        cls._patcher.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._patcher.stop()

    def test_fetch_returns_ast_text_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "x.py").write_text(
                "import os\n\ndef foo():\n    return 1\n",
                encoding="utf-8",
            )
            sync_vipr_file_index(root)
            out = fetch_chunks_for_paths(root, ["x.py"], chunk_type="ast", max_chunks=10)
            assert not out["not_indexed"]
            ast_chunks = [c for c in out["chunks"] if c["chunk_type"] == "ast"]
            assert ast_chunks
            assert ast_chunks[0]["ast_node_type"] == "FunctionDef"
            assert ast_chunks[0]["ast_node_name"] == "foo"
            assert "return 1" in ast_chunks[0]["text"]

    def test_execute_tool_json_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("hello world\n" * 20, encoding="utf-8")
            sync_vipr_file_index(root)
            raw = execute_tool(
                "get_chunks",
                {"paths": ["a.txt"], "max_chunks": 5},
                root,
            )
            data = json.loads(raw)
            assert "chunks" in data
            assert data["chunks"]
            assert data["chunks"][0]["path"] == "a.txt"
            assert "text" in data["chunks"][0]

    def test_execute_rejects_bad_chunk_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = execute_tool(
                "get_chunks",
                {"paths": ["a.txt"], "chunk_type": "nope"},
                root,
            )
            assert raw.startswith("Error:")
