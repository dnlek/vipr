"""`.vipr/files.json` file hash index."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from orchestrator.vipr_state import (
    files_json_path,
    list_indexed_paths,
    sync_vipr_files_json,
    vipr_dir,
)


class TestViprState(unittest.TestCase):
    def test_creates_vipr_and_files_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hello.txt").write_text("one\n", encoding="utf-8")
            sync_vipr_files_json(root)
            assert vipr_dir(root).is_dir()
            jp = files_json_path(root)
            assert jp.is_file()
            data = json.loads(jp.read_text(encoding="utf-8"))
            assert "hello.txt" in data
            assert data["hello.txt"]["hash"] and len(data["hello.txt"]["hash"]) == 64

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
            sync_vipr_files_json(root)
            data = json.loads(files_json_path(root).read_text(encoding="utf-8"))
            assert "tracked.py" in data
            assert "visible.txt" in data
            assert "ignored.tmp" not in data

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
            sync_vipr_files_json(root)
            data = json.loads(files_json_path(root).read_text(encoding="utf-8"))
            assert "ok.py" in data
            assert "node_modules/pkg/x.js" not in data

    def test_no_git_walk_respects_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("*.log\n", encoding="utf-8")
            (root / "keep.txt").write_text("a\n", encoding="utf-8")
            (root / "skip.log").write_text("b\n", encoding="utf-8")
            paths = list_indexed_paths(root)
            assert "keep.txt" in paths
            assert "skip.log" not in paths

    def test_preserves_extra_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vipr_dir(root).mkdir()
            jp = files_json_path(root)
            jp.write_text(
                json.dumps(
                    {"a.py": {"hash": "old", "note": "keep"}},
                    indent=2,
                ),
                encoding="utf-8",
            )
            (root / "a.py").write_text("new content\n", encoding="utf-8")
            sync_vipr_files_json(root)
            data = json.loads(jp.read_text(encoding="utf-8"))
            assert data["a.py"]["note"] == "keep"
            assert data["a.py"]["hash"] != "old"
            assert len(data["a.py"]["hash"]) == 64
