import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from orchestrator import config
from orchestrator.agent_loop import run_agent_loop


class TestAgentLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        (self.work_dir / "foo.py").write_text("x = 1\n")
        self._orig_enabled = config.AGENT_TOOLS_ENABLED
        self._orig_max = config.AGENT_MAX_ROUNDS
        self._orig_warn = getattr(config, "AGENT_DUPLICATE_TOOL_STREAK_WARN", 3)
        self._orig_abort = getattr(config, "AGENT_DUPLICATE_TOOL_STREAK_ABORT", 8)

    def tearDown(self):
        config.AGENT_TOOLS_ENABLED = self._orig_enabled
        config.AGENT_MAX_ROUNDS = self._orig_max
        config.AGENT_DUPLICATE_TOOL_STREAK_WARN = self._orig_warn
        config.AGENT_DUPLICATE_TOOL_STREAK_ABORT = self._orig_abort
        self.tmp.cleanup()

    def test_direct_final_output(self):
        final = {"new_files": [], "edits": [], "summary": "done"}
        with patch("orchestrator.agent_loop.ollama_chat", return_value=json.dumps(final)):
            result = run_agent_loop(
                [{"role": "user", "content": "implement x"}],
                work_dir=self.work_dir,
            )
        assert result == final

    def test_tool_call_then_final_output(self):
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
        tool_call = json.dumps({"tool": "get_code", "args": {"path": "foo.py"}})
        with patch("orchestrator.agent_loop.ollama_chat", return_value=tool_call):
            result = run_agent_loop(
                [{"role": "user", "content": "implement x"}],
                work_dir=self.work_dir,
                max_rounds=3,
            )
        assert result is None

    def test_no_json_triggers_retry(self):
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

    def test_no_json_triggers_ask_retry_hint(self):
        final = json.dumps({"answer": "ok"})
        responses = iter(["not json at all", final])
        with patch(
            "orchestrator.agent_loop.ollama_chat",
            side_effect=lambda *a, **kw: next(responses),
        ):
            result = run_agent_loop(
                [{"role": "user", "content": "x"}],
                work_dir=self.work_dir,
                tag="ask",
            )
        assert result["answer"] == "ok"

    def test_duplicate_tool_calls_skip_re_execution(self):
        """Same get_code args: first two runs hit disk; third+ get synthetic hint (no extra reads)."""
        config.AGENT_DUPLICATE_TOOL_STREAK_WARN = 3
        config.AGENT_DUPLICATE_TOOL_STREAK_ABORT = 20
        tool_call = json.dumps({"tool": "get_code", "args": {"path": "foo.py"}})
        with patch("orchestrator.agent_loop.ollama_chat", return_value=tool_call):
            exec_mock = MagicMock(return_value="BODY")
            with patch("orchestrator.agent_loop.execute_tool", exec_mock):
                run_agent_loop(
                    [{"role": "user", "content": "x"}],
                    work_dir=self.work_dir,
                    max_rounds=6,
                )
        assert exec_mock.call_count == 2

    def test_duplicate_tool_streak_aborts_loop(self):
        config.AGENT_DUPLICATE_TOOL_STREAK_WARN = 3
        config.AGENT_DUPLICATE_TOOL_STREAK_ABORT = 4
        tool_call = json.dumps({"tool": "get_code", "args": {"path": "foo.py"}})
        with patch("orchestrator.agent_loop.ollama_chat", return_value=tool_call):
            with patch("orchestrator.agent_loop.execute_tool", return_value="B"):
                result = run_agent_loop(
                    [{"role": "user", "content": "x"}],
                    work_dir=self.work_dir,
                    max_rounds=20,
                )
        assert result is None
