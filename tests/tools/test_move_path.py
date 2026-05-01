import tempfile
import unittest
from pathlib import Path

from orchestrator.tools.move_path import run as run_move


class TestMovePath(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        (self.work / "a").mkdir()
        (self.work / "a" / "f.py").write_text("x = 1\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_move_file(self):
        r = run_move({"from": "a/f.py", "to": "b/g.py"}, work_dir=self.work)
        assert "Moved" in r
        assert (self.work / "b" / "g.py").exists()
        assert not (self.work / "a" / "f.py").exists()

    def test_rejects_parent_escape(self):
        r = run_move({"from": "../outside.txt", "to": "x.txt"}, work_dir=self.work)
        assert r.startswith("Error:")

    def test_rejects_absolute(self):
        r = run_move({"from": "/etc/passwd", "to": "x.txt"}, work_dir=self.work)
        assert "Error:" in r

    def test_rejects_overwrite(self):
        (self.work / "b").mkdir()
        (self.work / "b" / "g.py").write_text("y\n", encoding="utf-8")
        r = run_move({"from": "a/f.py", "to": "b/g.py"}, work_dir=self.work)
        assert "already exists" in r
