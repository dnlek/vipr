import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config
from orchestrator.agent_loop import run_agent_loop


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
