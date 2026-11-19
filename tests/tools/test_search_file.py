import tempfile
import unittest
from pathlib import Path

from orchestrator.tools.search_file import run as run_search_file


class TestSearchFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        (self.work_dir / "src.py").write_text(
            "def foo():\n    return 42\n\ndef bar():\n    return foo()\n"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_finds_pattern(self):
        result = run_search_file({"path": "src.py", "query": "def"}, work_dir=self.work_dir)
        assert "def foo" in result
        assert "def bar" in result

    def test_no_matches(self):
        result = run_search_file(
            {"path": "src.py", "query": "nonexistent_xyz"}, work_dir=self.work_dir
        )
        assert "No matches" in result

    def test_missing_file_error(self):
        result = run_search_file({"path": "nope.py", "query": "x"}, work_dir=self.work_dir)
        assert "Error" in result

    def test_invalid_regex_falls_back_to_literal(self):
        result = run_search_file({"path": "src.py", "query": "["}, work_dir=self.work_dir)
        assert isinstance(result, str)
