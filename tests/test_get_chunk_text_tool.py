"""get_chunk_text implement tool."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.tools.dispatch import execute_tool
from orchestrator.vipr_state import sync_vipr_file_index


def _fake_embeddings_post(*_a, **_kw):
    class Resp:
        ok = True

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"embedding": [0.1, 0.2, 0.3]}

    return Resp()


class TestGetChunkTextTool(unittest.TestCase):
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

    def test_single_path_and_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "mod.py").write_text("def f():\n    return 1\n", encoding="utf-8")
            sync_vipr_file_index(root)
            raw = execute_tool(
                "get_chunk_text",
                {"path": "mod.py", "chunk_index": 0},
                root,
            )
            assert not raw.startswith("Error:")
            assert "mod.py" in raw
            assert "def f" in raw or "return 1" in raw

    def test_chunks_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            sync_vipr_file_index(root)
            raw = execute_tool(
                "get_chunk_text",
                {"chunks": [{"path": "a.py", "chunk_index": 0}]},
                root,
            )
            assert not raw.startswith("Error:")
            assert "a.py" in raw
            assert "x" in raw

    def test_missing_path_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = execute_tool("get_chunk_text", {"chunk_index": 0}, Path(tmp))
            assert raw.startswith("Error:")
