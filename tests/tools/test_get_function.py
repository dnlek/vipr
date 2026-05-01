import tempfile
import unittest
from pathlib import Path

from orchestrator.tools.get_function import run as run_get_function


class TestGetFunction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        source = (
            "def hello(name: str) -> str:\n"
            "    return f'hello {name}'\n"
            "\n"
            "def goodbye():\n"
            "    pass\n"
        )
        (self.work_dir / "mod.py").write_text(source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_finds_function(self):
        result = run_get_function({"path": "mod.py", "name": "hello"}, work_dir=self.work_dir)
        assert "def hello" in result
        assert "return" in result

    def test_missing_function_error(self):
        result = run_get_function(
            {"path": "mod.py", "name": "nonexistent"}, work_dir=self.work_dir
        )
        assert "Error" in result and "nonexistent" in result

    def test_missing_file_error(self):
        result = run_get_function({"path": "nope.py", "name": "fn"}, work_dir=self.work_dir)
        assert "Error" in result

    def test_syntax_error_file(self):
        (self.work_dir / "bad.py").write_text("def (:")
        result = run_get_function({"path": "bad.py", "name": "fn"}, work_dir=self.work_dir)
        assert "Error" in result
