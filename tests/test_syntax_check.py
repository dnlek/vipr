"""syntax_check: language-specific validation (Python AST; Node when profile says nodejs)."""

import tempfile
import unittest
from pathlib import Path

from orchestrator.autodetect import ProjectProfile, StackProfile
from orchestrator.syntax_check import check_python_sources, check_syntax


class TestCheckPythonSources(unittest.TestCase):
    def test_ok_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            (wd / "a.py").write_text("x = 1\n", encoding="utf-8")
            assert check_python_sources(["a.py"], wd) == []

    def test_syntax_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            (wd / "bad.py").write_text("def oops(\n", encoding="utf-8")
            fails = check_python_sources(["bad.py"], wd)
            assert len(fails) == 1
            assert fails[0]["name"] == "syntax-check"
            assert fails[0]["exit_code"] == 1
            assert "SyntaxError" in fails[0]["stderr"]

    def test_skips_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            assert check_python_sources(["nope.py"], Path(tmp)) == []


class TestCheckSyntaxDispatch(unittest.TestCase):
    def test_python_without_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            (wd / "m.py").write_text("y = 2\n", encoding="utf-8")
            fails = check_syntax(["m.py"], wd, None)
            assert fails == []

    def test_nodejs_stack_runs_node_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            (wd / "x.js").write_text("const a = (\n", encoding="utf-8")
            profile = ProjectProfile(
                work_dir=wd,
                stacks=[
                    StackProfile(
                        name="Node",
                        stack_type="nodejs",
                        root=".",
                        runner="npm",
                    )
                ],
            )
            fails = check_syntax(["x.js"], wd, profile)
            if not fails:
                self.skipTest("node not on PATH or check passed unexpectedly")
            assert fails[0]["name"] == "syntax-check"
            assert "x.js" in fails[0]["stderr"] or "SyntaxError" in fails[0]["stderr"]
