"""vector_search tool and vector_search_indexed_chunks."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.tools.dispatch import execute_tool
from orchestrator.vector_index import vector_search_indexed_chunks
from orchestrator.vipr_state import sync_vipr_file_index


def _fake_embeddings_vec() -> list[float]:
    return [0.0, 1.0, 0.0, 0.0]


def _fake_embeddings_post(*_a, **_kw):
    class Resp:
        ok = True

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"embedding": _fake_embeddings_vec()}

    return Resp()


class TestVectorSearchTool(unittest.TestCase):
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

    def test_vector_search_returns_chunk_ids_and_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("def x():\n    return 1\n", encoding="utf-8")
            (root / "b.py").write_text("def y():\n    return 2\n", encoding="utf-8")
            sync_vipr_file_index(root)
            out = vector_search_indexed_chunks(root, "return value", top_k=5)
            assert not out["notes"] or "Too many" not in str(out["notes"])
            assert len(out["matches"]) >= 1
            m0 = out["matches"][0]
            assert "chunk_id" in m0
            assert "file_id" in m0
            assert "path" in m0
            assert "similarity" in m0
            assert "text" in m0

    def test_execute_tool_with_file_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "only.py").write_text("def z():\n    pass\n", encoding="utf-8")
            sync_vipr_file_index(root)
            import sqlite3

            from orchestrator.vipr_state import vipr_db_path

            with sqlite3.connect(vipr_db_path(root)) as conn:
                fid = conn.execute(
                    "SELECT id FROM files WHERE path = ?",
                    ("only.py",),
                ).fetchone()[0]

            raw = execute_tool(
                "vector_search",
                {"query": "function", "top_k": 3, "file_ids": [fid]},
                root,
            )
            data = json.loads(raw)
            assert data["matches"]
            for m in data["matches"]:
                assert m["file_id"] == fid

    def test_rejects_empty_query(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = execute_tool("vector_search", {"query": "  "}, Path(tmp))
            assert raw.startswith("Error:")

    def test_embedding_dimension_mismatch_skipped(self) -> None:
        """Stored blob 4 floats; query returns 3 floats -> no crash, note or empty matches."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "t.py").write_text("def f(): return 0\n", encoding="utf-8")
            sync_vipr_file_index(root)

            def bad_post(*_a, **_kw):
                class Resp:
                    ok = True

                    def raise_for_status(self) -> None:
                        pass

                    def json(self) -> dict:
                        return {"embedding": [1.0, 0.0, 0.0]}

                return Resp()

            with mock.patch("orchestrator.vipr_state.requests.post", side_effect=bad_post):
                out = vector_search_indexed_chunks(root, "x", top_k=5)
            assert any("embedding size" in n for n in out["notes"]) or not out["matches"]
