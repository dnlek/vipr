import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config
from orchestrator.tools import (
    IMPLEMENT_TOOLS,
    PLAN_TOOLS,
    REVIEW_TOOLS,
    TOOL_REGISTRY,
    _agent_summarize_linter_results,
    _agent_summarize_test_results,
    _tool_get_code,
    _tool_get_function,
    _tool_get_lines,
    _tool_run_command,
    _tool_search_file,
    build_tools_prompt,
    execute_tool,
)


class TestGetCode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_existing_file_returned(self):
        (self.work_dir / "foo.py").write_text("print('hello')")
        result = _tool_get_code({"path": "foo.py"}, work_dir=self.work_dir)
        assert result == "print('hello')"

    def test_missing_file_error(self):
        result = _tool_get_code({"path": "missing.py"}, work_dir=self.work_dir)
        assert "Error" in result and "missing.py" in result

    def test_large_file_truncated(self):
        big = "x" * 20000
        (self.work_dir / "big.py").write_text(big)
        result = _tool_get_code({"path": "big.py"}, work_dir=self.work_dir)
        assert "truncated" in result
        assert len(result) < len(big)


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
        result = _tool_get_function({"path": "mod.py", "name": "hello"}, work_dir=self.work_dir)
        assert "def hello" in result
        assert "return" in result

    def test_missing_function_error(self):
        result = _tool_get_function(
            {"path": "mod.py", "name": "nonexistent"}, work_dir=self.work_dir
        )
        assert "Error" in result and "nonexistent" in result

    def test_missing_file_error(self):
        result = _tool_get_function({"path": "nope.py", "name": "fn"}, work_dir=self.work_dir)
        assert "Error" in result

    def test_syntax_error_file(self):
        (self.work_dir / "bad.py").write_text("def (:")
        result = _tool_get_function({"path": "bad.py", "name": "fn"}, work_dir=self.work_dir)
        assert "Error" in result


class TestGetLines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        (self.work_dir / "f.py").write_text("line1\nline2\nline3\nline4\nline5\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_basic_range(self):
        result = _tool_get_lines({"path": "f.py", "start": 2, "end": 4}, work_dir=self.work_dir)
        assert "2: line2" in result
        assert "4: line4" in result

    def test_single_line(self):
        result = _tool_get_lines({"path": "f.py", "start": 3, "end": 3}, work_dir=self.work_dir)
        assert "3: line3" in result
        assert "line2" not in result

    def test_out_of_range_clamped(self):
        result = _tool_get_lines({"path": "f.py", "start": 4, "end": 999}, work_dir=self.work_dir)
        assert "Error" not in result

    def test_missing_file_error(self):
        result = _tool_get_lines({"path": "nope.py", "start": 1, "end": 2}, work_dir=self.work_dir)
        assert "Error" in result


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
        result = _tool_search_file({"path": "src.py", "query": "def"}, work_dir=self.work_dir)
        assert "def foo" in result
        assert "def bar" in result

    def test_no_matches(self):
        result = _tool_search_file(
            {"path": "src.py", "query": "nonexistent_xyz"}, work_dir=self.work_dir
        )
        assert "No matches" in result

    def test_missing_file_error(self):
        result = _tool_search_file({"path": "nope.py", "query": "x"}, work_dir=self.work_dir)
        assert "Error" in result

    def test_invalid_regex_falls_back_to_literal(self):
        result = _tool_search_file({"path": "src.py", "query": "["}, work_dir=self.work_dir)
        # Should not raise — invalid regex treated as literal
        assert isinstance(result, str)


class TestRunCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self._orig_allow = config.AGENT_ALLOW_RUN_COMMAND

    def tearDown(self):
        config.AGENT_ALLOW_RUN_COMMAND = self._orig_allow
        self.tmp.cleanup()

    def test_disabled_by_default(self):
        config.AGENT_ALLOW_RUN_COMMAND = False
        result = _tool_run_command({"cmd": "echo hi"}, work_dir=self.work_dir)
        assert "disabled" in result.lower()

    def test_enabled_runs_command(self):
        config.AGENT_ALLOW_RUN_COMMAND = True
        result = _tool_run_command({"cmd": "echo hello_world"}, work_dir=self.work_dir)
        assert "hello_world" in result

    def test_empty_cmd_error(self):
        config.AGENT_ALLOW_RUN_COMMAND = True
        result = _tool_run_command({"cmd": ""}, work_dir=self.work_dir)
        assert "Error" in result


class TestExecuteTool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unknown_tool_error(self):
        result = execute_tool("nonexistent", {}, self.work_dir)
        assert "Error" in result and "nonexistent" in result

    def test_dispatches_get_code(self):
        (self.work_dir / "x.py").write_text("# content")
        result = execute_tool("get_code", {"path": "x.py"}, self.work_dir)
        assert "# content" in result

    def test_handler_exception_returns_error_string(self):
        with patch.dict(TOOL_REGISTRY, {"bad_tool": {
            "description": "test",
            "params": {},
            "handler": lambda *a, **kw: 1 / 0,
        }}):
            result = execute_tool("bad_tool", {}, self.work_dir)
        assert "Error" in result


class TestBuildToolsPrompt(unittest.TestCase):
    def test_all_tools_included_by_default(self):
        prompt = build_tools_prompt()
        for name in TOOL_REGISTRY:
            assert name in prompt

    def test_subset_filters_tools(self):
        prompt = build_tools_prompt(["get_code", "search_repo"])
        assert "get_code" in prompt
        assert "search_repo" in prompt
        assert "run_command" not in prompt

    def test_empty_subset_returns_empty(self):
        prompt = build_tools_prompt([])
        assert prompt == ""

    def test_tool_call_format_shown(self):
        prompt = build_tools_prompt(["get_code"])
        assert '"tool"' in prompt

    def test_plan_tools_subset(self):
        prompt = build_tools_prompt(PLAN_TOOLS)
        assert "get_code" in prompt
        assert "run_command" not in prompt
        assert "run_tests" not in prompt

    def test_implement_tools_has_run_tools(self):
        prompt = build_tools_prompt(IMPLEMENT_TOOLS)
        assert "run_tests" in prompt
        assert "run_linter" in prompt

    def test_review_tools_no_run(self):
        prompt = build_tools_prompt(REVIEW_TOOLS)
        assert "run_command" not in prompt
        assert "run_tests" not in prompt


class TestAgentToolRunSummaries(unittest.TestCase):
    def test_tests_all_pass(self):
        out = _agent_summarize_test_results(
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
        out = _agent_summarize_test_results(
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
        out = _agent_summarize_test_results(
            [{"name": "pytest", "exit_code": 1, "stdout": log, "stderr": ""}]
        )
        assert "tests/a.py::test_one:42" in out

    def test_linter_all_pass(self):
        out = _agent_summarize_linter_results(
            [{"name": "ruff", "exit_code": 0, "stdout": "", "stderr": ""}]
        )
        assert out == "linter ok"

    def test_linter_ruff_many_issues(self):
        lines = [f"src/x.py:{i}:1: E501 Message {i} is too long here" for i in range(1, 16)]
        log = "\n".join(lines)
        out = _agent_summarize_linter_results(
            [{"name": "ruff", "exit_code": 1, "stdout": log, "stderr": ""}]
        )
        assert "15 issue(s)" in out
        assert "showing 10" in out or "10 (top" in out
        assert out.count("src/x.py:") == 10


class TestAgentLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        (self.work_dir / "foo.py").write_text("x = 1\n")
        self._orig_enabled = config.AGENT_TOOLS_ENABLED
        self._orig_max = config.AGENT_MAX_ROUNDS

    def tearDown(self):
        config.AGENT_TOOLS_ENABLED = self._orig_enabled
        config.AGENT_MAX_ROUNDS = self._orig_max
        self.tmp.cleanup()

    def test_direct_final_output(self):
        import json

        from orchestrator.agent_loop import run_agent_loop

        final = {"new_files": [], "edits": [], "summary": "done"}
        with patch("orchestrator.agent_loop.ollama_chat", return_value=json.dumps(final)):
            result = run_agent_loop(
                [{"role": "user", "content": "implement x"}],
                work_dir=self.work_dir,
            )
        assert result == final

    def test_tool_call_then_final_output(self):
        import json

        from orchestrator.agent_loop import run_agent_loop

        tool_call = json.dumps({"tool": "get_code", "args": {"path": "foo.py"}})
        final = json.dumps({"edits": [], "summary": "done"})
        responses = iter([tool_call, final])
        with patch(
            "orchestrator.agent_loop.ollama_chat",
            side_effect=lambda *a, **kw: next(responses),
        ):
            result = run_agent_loop(
                [{"role": "user", "content": "implement x"}],
                work_dir=self.work_dir,
            )
        assert result["summary"] == "done"

    def test_max_rounds_returns_none(self):
        import json

        from orchestrator.agent_loop import run_agent_loop

        tool_call = json.dumps({"tool": "get_code", "args": {"path": "foo.py"}})
        with patch("orchestrator.agent_loop.ollama_chat", return_value=tool_call):
            result = run_agent_loop(
                [{"role": "user", "content": "implement x"}],
                work_dir=self.work_dir,
                max_rounds=3,
            )
        assert result is None

    def test_no_json_triggers_retry(self):
        import json

        from orchestrator.agent_loop import run_agent_loop

        final = json.dumps({"edits": [], "summary": "ok"})
        responses = iter(["not json at all", final])
        with patch(
            "orchestrator.agent_loop.ollama_chat",
            side_effect=lambda *a, **kw: next(responses),
        ):
            result = run_agent_loop(
                [{"role": "user", "content": "x"}],
                work_dir=self.work_dir,
            )
        assert result["summary"] == "ok"
