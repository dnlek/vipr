"""Lint output filtered to files touched in the current cycle."""

import unittest

from orchestrator.executor import (
    failures_have_actionable_output,
    filter_failures_lint_to_touched,
    filter_linter_output_to_touched,
    path_from_lint_summary_line,
)


class TestLintTouchedFilter(unittest.TestCase):
    def test_compact_line_path(self):
        line = "tests/foo.py:12:3: E501 line too long here"
        assert path_from_lint_summary_line(line) == "tests/foo.py"

    def test_filter_keeps_only_touched(self):
        stdout = """tests/a.py:1:1: E1 first
tests/b.py:2:2: E2 second
"""
        out = filter_linter_output_to_touched(stdout, ["tests/a.py"])
        assert "tests/a.py" in out
        assert "tests/b.py" not in out

    def test_filter_empty_touched_returns_unchanged(self):
        s = "x.py:1:1: E9 x\n"
        assert filter_linter_output_to_touched(s, None) == s
        assert filter_linter_output_to_touched(s, []) == s

    def test_filter_failures_lint_only(self):
        failures = [
            {
                "name": "lint:python",
                "stdout": "pkg/m.py:1:1: F401 unused\nother/z.py:2:2: E501 long\n",
                "stderr": "",
                "exit_code": 1,
            },
            {"name": "syntax-check", "stdout": "", "stderr": "SyntaxError\n", "exit_code": 1},
        ]
        out = filter_failures_lint_to_touched(failures, ["pkg/m.py"])
        assert "pkg/m.py" in out[0]["stdout"]
        assert "other/z.py" not in out[0]["stdout"]
        assert out[1]["stderr"] == failures[1]["stderr"]

    def test_failures_have_actionable_output(self):
        assert not failures_have_actionable_output(
            [{"name": "lint:x", "stdout": "  \n", "stderr": "", "exit_code": 1}]
        )
        assert failures_have_actionable_output(
            [{"name": "lint:x", "stdout": "x.py:1:1: E1 y", "stderr": "", "exit_code": 1}]
        )
