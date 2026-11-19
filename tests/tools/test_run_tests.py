import unittest

from orchestrator.tools.summarize import summarize_test_results


class TestRunTestsSummarize(unittest.TestCase):
    def test_tests_all_pass(self):
        out = summarize_test_results(
            [{"name": "pytest", "exit_code": 0, "stdout": "...", "stderr": ""}]
        )
        assert out == "tests ok"

    def test_tests_pytest_failures_truncated(self):
        log = """\
=========================== short test summary info ============================
FAILED tests/a.py::test_one - AssertionError: not equal
FAILED tests/b.py::test_two - ValueError: bad
FAILED tests/c.py::test_three - RuntimeError: x
FAILED tests/d.py::test_four - RuntimeError: y
"""
        out = summarize_test_results(
            [{"name": "pytest", "exit_code": 1, "stdout": log, "stderr": ""}]
        )
        assert out.startswith("Tests not ok. Failed ")
        assert "and 2 other test(s)" in out
        assert "tests/a.py::test_one" in out

    def test_tests_pytest_includes_trace_line(self):
        log = """\
=========================== short test summary info ============================
FAILED tests/a.py::test_one - AssertionError: boom

tests/a.py:42: in test_one
    assert False
"""
        out = summarize_test_results(
            [{"name": "pytest", "exit_code": 1, "stdout": log, "stderr": ""}]
        )
        assert "tests/a.py::test_one:42" in out
