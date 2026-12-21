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

    def _run_tool(self, call, **kw):
        responses = iter([json.dumps(call), json.dumps({"summary": "done"})])
        seen = []

        def chat(history, **_kw):
            seen.append(history[-1]["content"])
            return next(responses)

        with (
            patch("orchestrator.agent_loop.ollama_chat", side_effect=chat),
            patch("orchestrator.agent_loop.execute_tool", return_value="ran") as ex,
        ):
            result = run_agent_loop([{"role": "user", "content": "x"}], self.work_dir, **kw)
        return result, ex, seen

    def test_tool_outside_allowed_set_not_dispatched(self):
        result, ex, seen = self._run_tool(
            {"tool": "run_command", "args": {"command": "ls"}}, tools=["get_code"]
        )
        assert result == {"summary": "done"}  # loop continued
        ex.assert_not_called()
        assert "run_command" in seen[1] and "get_code" in seen[1]

    def test_tools_none_dispatches_any_tool(self):
        _, ex, _ = self._run_tool({"tool": "run_command", "args": {"command": "ls"}})
        ex.assert_called_once()

    def test_apply_patch_limited_to_patch_paths(self):
        patch_txt = "--- a/foo.py\n+++ b/foo.py\n@@ -1 +1 @@\n-x\n+y\n"
        call = {"tool": "apply_patch", "args": {"patch": patch_txt}}
        _, ex, seen = self._run_tool(call, tools=["apply_patch"], patch_paths=["bar.py"])
        ex.assert_not_called()
        assert "foo.py" in seen[1]
        _, ex, _ = self._run_tool(call, tools=["apply_patch"], patch_paths=["foo.py"])
        ex.assert_called_once()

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
        """Same get_code args: first two runs hit disk; third+ get synthetic hint (no reads)."""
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

    def test_repo_map_in_system_once_and_keywordless_call_skipped(self):
        seen = []
        replies = iter([
            json.dumps({"tool": "repo_map", "args": {}}),
            json.dumps({"tool": "repo_map", "args": {"keyword": "foo"}}),
            json.dumps({"answer": "ok"}),
        ])

        def chat(msgs, **kw):
            seen.append(list(msgs))
            return next(replies)

        exec_mock = MagicMock(return_value="KW")
        with (
            patch("orchestrator.agent_loop.ollama_chat", side_effect=chat),
            patch("orchestrator.agent_loop.execute_tool", exec_mock),
        ):
            run_agent_loop(
                [{"role": "system", "content": "SYS"}, {"role": "user", "content": "x"}],
                work_dir=self.work_dir,
                max_rounds=5,
                repo_map="MAPBODY",
            )
        assert seen[0][0]["content"].count("MAPBODY") == 1
        assert exec_mock.call_count == 1
        assert exec_mock.call_args[0][1] == {"keyword": "foo"}
        assert any(
            "repo map already in system message" in str(m["content"]) for m in seen[1]
        )

    def test_duplicate_tool_streak_aborts_loop(self):
        config.AGENT_DUPLICATE_TOOL_STREAK_WARN = 3
        config.AGENT_DUPLICATE_TOOL_STREAK_ABORT = 4
        tool_call = json.dumps({"tool": "get_code", "args": {"path": "foo.py"}})
        with (
            patch("orchestrator.agent_loop.ollama_chat", return_value=tool_call),
            patch("orchestrator.agent_loop.execute_tool", return_value="B"),
        ):
            result = run_agent_loop(
                [{"role": "user", "content": "x"}],
                work_dir=self.work_dir,
                max_rounds=20,
            )
        assert result is None


class TestCompaction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self._orig = (
            config.AGENT_TOOL_OUTPUT_TOKENS,
            config.AGENT_CONTEXT_BUDGET,
            config.AGENT_KEEP_ROUNDS,
        )

    def tearDown(self):
        (
            config.AGENT_TOOL_OUTPUT_TOKENS,
            config.AGENT_CONTEXT_BUDGET,
            config.AGENT_KEEP_ROUNDS,
        ) = self._orig
        self.tmp.cleanup()

    def _run(self, n_tools, result):
        sent = []
        calls = [
            json.dumps({"tool": "get_code", "args": {"path": f"src/f{i}.py"}})
            for i in range(n_tools)
        ]
        responses = iter([*calls, json.dumps({"summary": "done"})])

        def fake_chat(history, **kw):
            sent.append([dict(m) for m in history])
            return next(responses)

        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "review the thing"},
        ]
        with patch("orchestrator.agent_loop.ollama_chat", side_effect=fake_chat), patch(
            "orchestrator.agent_loop.execute_tool", return_value=result
        ):
            out = run_agent_loop(msgs, work_dir=self.work_dir)
        assert out == {"summary": "done"}
        return sent

    def test_long_output_capped_keeps_refs(self):
        from orchestrator.index import _encoding

        config.AGENT_TOOL_OUTPUT_TOKENS = 200
        config.AGENT_CONTEXT_BUDGET = 10**9
        lines = [f"line {i} filler text here" for i in range(400)]
        lines[200] = "see a/b.py:12 for the bug"
        sent = self._run(1, "\n".join(lines))
        tool_msg = sent[-1][-1]["content"]
        assert len(_encoding().encode(tool_msg)) <= 200 + 20
        assert "a/b.py:12" in tool_msg
        assert "lines cut] ..." in tool_msg

    def test_compacts_to_scratchpad(self):
        config.AGENT_TOOL_OUTPUT_TOKENS = 2000
        config.AGENT_KEEP_ROUNDS = 2
        config.AGENT_CONTEXT_BUDGET = 150
        sent = self._run(5, "result text " * 40)
        last = sent[-1]
        assert len(last) == 2 + 1 + 4
        assert last[0]["role"] == "system"
        assert last[1]["content"] == "review the thing"
        pad = last[2]
        assert pad["role"] == "user"
        for h in ("## Goal", "## Files", "## Facts", "## Open"):
            assert h in pad["content"]
        assert "src/f0.py" in pad["content"] and "src/f2.py" in pad["content"]
        assert "src/f3.py" not in pad["content"]
        assert "src/f3.py" in last[3]["content"]

    def test_under_budget_unchanged(self):
        config.AGENT_CONTEXT_BUDGET = 10**9
        sent = self._run(3, "short")
        assert len(sent[-1]) == 2 + 6
        assert not any("## Goal" in m["content"] for m in sent[-1])
