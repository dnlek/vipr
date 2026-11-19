import tempfile
import unittest
from pathlib import Path

from orchestrator.tools.get_lines import run as run_get_lines


class TestGetLines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        (self.work_dir / "f.py").write_text("line1\nline2\nline3\nline4\nline5\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_basic_range(self):
        result = run_get_lines({"path": "f.py", "start": 2, "end": 4}, work_dir=self.work_dir)
        assert "2: line2" in result
        assert "4: line4" in result

    def test_single_line(self):
        result = run_get_lines({"path": "f.py", "start": 3, "end": 3}, work_dir=self.work_dir)
        assert "3: line3" in result
        assert "line2" not in result

    def test_out_of_range_clamped(self):
        result = run_get_lines({"path": "f.py", "start": 4, "end": 999}, work_dir=self.work_dir)
        assert "Error" not in result

    def test_missing_file_error(self):
        result = run_get_lines({"path": "nope.py", "start": 1, "end": 2}, work_dir=self.work_dir)
        assert "Error" in result
