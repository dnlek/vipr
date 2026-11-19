import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator.tools import build_tools_prompt, execute_tool
from orchestrator.tools._constants import ASK_TOOLS, IMPLEMENT_TOOLS, PLAN_TOOLS, REVIEW_TOOLS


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
        with patch.dict(
            "orchestrator.tools.dispatch.TOOL_REGISTRY",
            {
                "bad_tool": {
                    "description": "test",
                    "params": {},
                    "handler": lambda *a, **kw: 1 / 0,
                }
            },
            clear=False,
        ):
            result = execute_tool("bad_tool", {}, self.work_dir)
        assert "Error" in result

    def test_repo_map_tool(self):
        (self.work_dir / "a.py").write_text("x = 1\n")
        out = execute_tool("repo_map", {}, self.work_dir)
        assert "a.py" in out
        assert "refs=" in out


class TestBuildToolsPrompt(unittest.TestCase):
    def test_all_tools_included_by_default(self):
        from orchestrator.tools.registry import TOOL_REGISTRY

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
        assert "repo_map" in prompt
        assert "get_code" in prompt
        assert "run_command" not in prompt
        assert "run_tests" not in prompt

    def test_ask_tools_read_only(self):
        prompt = build_tools_prompt(ASK_TOOLS)
        assert "get_chunk_text" in prompt
        assert "run_command" not in prompt
        assert "run_tests" not in prompt
        assert "run_linter" not in prompt
        assert "move_path" not in prompt

    def test_implement_tools_has_run_tools(self):
        prompt = build_tools_prompt(IMPLEMENT_TOOLS)
        assert "apply_patch" in prompt
        assert "run_tests" in prompt
        assert "run_linter" in prompt

    def test_review_tools_no_run(self):
        prompt = build_tools_prompt(REVIEW_TOOLS)
        assert "run_command" not in prompt
        assert "run_tests" not in prompt
