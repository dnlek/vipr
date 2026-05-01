"""Tests for reference-sorted repo map."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config
from orchestrator.repo_map import build_repo_map


class TestRepoMap(unittest.TestCase):
    def test_empty_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            assert build_repo_map(Path(tmp)) == ""

    def test_sorts_by_inbound_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "y.py").write_text("pass\n")
            (root / "x.py").write_text("import y\n")
            (root / "z.py").write_text("import y\nimport x\n")
            m = build_repo_map(root)
            lines = [ln for ln in m.splitlines() if ln.endswith(".py")]
            assert lines == ["y.py", "x.py", "z.py"], lines

    def test_relative_import_counts_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            (root / "pkg" / "__init__.py").write_text("")
            (root / "pkg" / "b.py").write_text("X = 1\n")
            (root / "pkg" / "a.py").write_text("from . import b\n")
            (root / "root_import.py").write_text("import pkg.b\n")
            m = build_repo_map(root)
            lines = [ln for ln in m.splitlines() if ln.endswith(".py")]
            # pkg/b.py referenced from pkg/a.py and root_import.py
            assert lines[0] == "pkg/b.py", lines
            assert "pkg/a.py" in lines and "root_import.py" in lines

    def test_max_repo_map_files_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(6):
                (root / f"f{i}.py").write_text("pass\n")
            with patch.object(config, "MAX_REPO_MAP_FILES", 3):
                m = build_repo_map(root)
            lines = [ln for ln in m.splitlines() if ln.endswith(".py")]
            assert len(lines) == 3
            assert "MAX_REPO_MAP_FILES" in m or "lower-ranked" in m
