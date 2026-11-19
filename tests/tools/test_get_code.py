import tempfile
import unittest
from pathlib import Path

from orchestrator.tools.get_code import run as run_get_code


class TestGetCode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_existing_file_returned(self):
        (self.work_dir / "foo.py").write_text("print('hello')")
        result = run_get_code({"path": "foo.py"}, work_dir=self.work_dir)
        assert result == "print('hello')"

    def test_missing_file_error(self):
        result = run_get_code({"path": "missing.py"}, work_dir=self.work_dir)
        assert "Error" in result and "missing.py" in result

    def test_large_file_truncated(self):
        big = "x" * 20000
        (self.work_dir / "big.py").write_text(big)
        result = run_get_code({"path": "big.py"}, work_dir=self.work_dir)
        assert "truncated" in result
        assert len(result) < len(big)
