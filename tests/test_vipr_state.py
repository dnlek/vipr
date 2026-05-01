"""`.vipr/files.db` SQLite file index."""

import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.vipr_state import (
    list_indexed_paths,
    sync_vipr_file_index,
    vipr_db_path,
    vipr_dir,
)


def _fake_embeddings_post(*_a, **_kw):
    class Resp:
        ok = True

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"embedding": [0.125, 0.25, 0.375]}

    return Resp()


_mock_post = mock.patch(
    "orchestrator.vipr_state.requests.post",
    side_effect=_fake_embeddings_post,
)


def setUpModule() -> None:
    _mock_post.start()


def tearDownModule() -> None:
    _mock_post.stop()


def _row(conn: sqlite3.Connection, path: str) -> tuple | None:
    cur = conn.execute(
        "SELECT id, path, hash, size, mtime, token_count, last_indexed "
        "FROM files WHERE path = ?",
        (path,),
    )
    return cur.fetchone()


class TestViprState(unittest.TestCase):
    def test_creates_vipr_db_and_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hello.txt").write_text("one\n", encoding="utf-8")
            sync_vipr_file_index(root)
            assert vipr_dir(root).is_dir()
            dbp = vipr_db_path(root)
            assert dbp.is_file()
            with sqlite3.connect(dbp) as conn:
                cur = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='files'"
                )
                assert cur.fetchone() is not None
                row = _row(conn, "hello.txt")
                assert row is not None
                _id, pth, h, size, mtime, tok, ts = row
                assert _id >= 1
                assert pth == "hello.txt"
                assert len(h) == 64
                assert size == len(b"one\n")
                assert isinstance(mtime, float)
                assert isinstance(tok, int)
                assert tok >= 0
                assert ts is not None and str(ts).strip() != ""
                n_chunks = conn.execute(
                    "SELECT COUNT(*) FROM chunks WHERE file_id = ?",
                    (_id,),
                ).fetchone()[0]
                assert n_chunks >= 1

    def test_python_file_stores_ast_chunk_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "m.py").write_text("def a():\n    return 1\n", encoding="utf-8")
            sync_vipr_file_index(root)
            with sqlite3.connect(vipr_db_path(root)) as conn:
                row = _row(conn, "m.py")
                assert row is not None
                fid = row[0]
                rows = conn.execute(
                    "SELECT chunk_type, ast_node_type, ast_node_name, ast_depth "
                    "FROM chunks WHERE file_id = ? ORDER BY chunk_index",
                    (fid,),
                ).fetchall()
                assert any(r[0] == "ast" for r in rows)
                ast = next(r for r in rows if r[0] == "ast")
                assert ast[1] == "FunctionDef"
                assert ast[2] == "a"
                assert ast[3] == 0

    def test_git_tracked_and_untracked_respect_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "test"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            (root / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
            (root / "tracked.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(
                ["git", "add", ".gitignore", "tracked.py"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "commit", "-m", "init", "--no-verify"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            (root / "ignored.tmp").write_text("nope\n", encoding="utf-8")
            (root / "visible.txt").write_text("yes\n", encoding="utf-8")
            sync_vipr_file_index(root)
            with sqlite3.connect(vipr_db_path(root)) as conn:
                assert _row(conn, "tracked.py") is not None
                assert _row(conn, "visible.txt") is not None
                assert _row(conn, "ignored.tmp") is None

    def test_skips_node_modules_even_if_untracked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "test"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            (root / "ok.py").write_text("pass\n", encoding="utf-8")
            nm = root / "node_modules" / "pkg"
            nm.mkdir(parents=True)
            (nm / "x.js").write_text("x\n", encoding="utf-8")
            subprocess.run(["git", "add", "ok.py"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "init", "--no-verify"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            sync_vipr_file_index(root)
            with sqlite3.connect(vipr_db_path(root)) as conn:
                assert _row(conn, "ok.py") is not None
                assert _row(conn, "node_modules/pkg/x.js") is None

    def test_no_git_walk_respects_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("*.log\n", encoding="utf-8")
            (root / "keep.txt").write_text("a\n", encoding="utf-8")
            (root / "skip.log").write_text("b\n", encoding="utf-8")
            paths = list_indexed_paths(root)
            assert "keep.txt" in paths
            assert "skip.log" not in paths

    def test_removes_stale_db_row_when_file_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root / "gone.py"
            f.write_text("x = 1\n", encoding="utf-8")
            sync_vipr_file_index(root)
            with sqlite3.connect(vipr_db_path(root)) as conn:
                assert _row(conn, "gone.py") is not None
            f.unlink()
            sync_vipr_file_index(root)
            with sqlite3.connect(vipr_db_path(root)) as conn:
                assert _row(conn, "gone.py") is None

    def test_second_sync_skips_embedding_when_hash_unchanged(self) -> None:
        from orchestrator import vipr_state

        post_mock = vipr_state.requests.post
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stable.txt").write_text("same content\n", encoding="utf-8")
            sync_vipr_file_index(root)
            first_calls = post_mock.call_count
            sync_vipr_file_index(root)
            assert post_mock.call_count == first_calls

    def test_hash_change_replaces_chunks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root / "mut.txt"
            f.write_text("version one\n", encoding="utf-8")
            sync_vipr_file_index(root)
            with sqlite3.connect(vipr_db_path(root)) as conn:
                row = _row(conn, "mut.txt")
                assert row is not None
                fid = row[0]
                old_hash = row[2]
                n1 = conn.execute(
                    "SELECT COUNT(*) FROM chunks WHERE file_id = ?",
                    (fid,),
                ).fetchone()[0]
                assert n1 >= 1
            f.write_text("version two is longer text\n", encoding="utf-8")
            sync_vipr_file_index(root)
            with sqlite3.connect(vipr_db_path(root)) as conn:
                row2 = _row(conn, "mut.txt")
                assert row2 is not None
                assert row2[0] == fid
                n2 = conn.execute(
                    "SELECT COUNT(*) FROM chunks WHERE file_id = ?",
                    (fid,),
                ).fetchone()[0]
                assert n2 >= 1
                assert row2[2] != old_hash
