import unittest

from orchestrator.tools.summarize import summarize_linter_results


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
