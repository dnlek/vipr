import unittest

from orchestrator.tools.summarize import (
    compact_linter_stdout,
    extract_ruff_pretty_issue_lines,
    summarize_linter_results,
)


class TestRunLinterSummarize(unittest.TestCase):
    def test_linter_all_pass(self):
        out = summarize_linter_results(
            [{"name": "ruff", "exit_code": 0, "stdout": "", "stderr": ""}]
        )
        assert out == "linter ok"

    def test_linter_ruff_many_issues(self):
        lines = [f"src/x.py:{i}:1: E501 Message {i} is too long here" for i in range(1, 16)]
        log = "\n".join(lines)
        out = summarize_linter_results(
            [{"name": "ruff", "exit_code": 1, "stdout": log, "stderr": ""}]
        )
        assert "15 issue(s)" in out
        assert "showing 10" in out or "10 (top" in out
        assert out.count("src/x.py:") == 10

    def test_ruff_pretty_multiline_one_line_each(self):
        ruff = """\
PTH201 [*] Do not pass the current directory explicitly to `Path`
  --> tests/test_autodetect.py:73:45
   |
71 |     def _make(self, *roots: str) -> ProjectProfile:
72 |         stacks = []
   |                                             ^^^
   |
help: Remove the current directory argument

W293 [*] Blank line contains whitespace
  --> tests/test_autodetect.py:85:1
   |
84 |     def test_x(self):
85 |
   | ^
help: Remove whitespace from blank line
"""
        lines, total = extract_ruff_pretty_issue_lines(ruff)
        assert total == 2
        assert len(lines) == 2
        assert "tests/test_autodetect.py:73:45" in lines[0]
        assert "PTH201" in lines[0]
        assert "Remove the current directory" in lines[0]
        assert "W293" in lines[1]

        compact = compact_linter_stdout(ruff, "lint:python", "lint")
        assert "-->" not in compact
        assert "help:" not in compact.lower()
        out = summarize_linter_results(
            [{"name": "lint:python", "exit_code": 1, "stdout": compact, "stderr": ""}]
        )
        assert "2 issue(s)" in out
        assert "PTH201" in out
