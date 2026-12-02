"""implement() routes planner ``answer_question`` intent to the ask flow."""

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import config


class TestImplementPlannerAsk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name)
        self._wd = config.WORK_DIR
        self._plan = config.PLAN_ENABLED
        self._agent = config.AGENT_TOOLS_ENABLED
        self._ctx = config.PROJECT_CONTEXT
        self._profile = config.PROJECT_PROFILE
        config.WORK_DIR = self.wd
        config.PLAN_ENABLED = True
        config.AGENT_TOOLS_ENABLED = True
        config.PROJECT_CONTEXT = ""
        config.PROJECT_PROFILE = None

    def tearDown(self):
        config.WORK_DIR = self._wd
        config.PLAN_ENABLED = self._plan
        config.AGENT_TOOLS_ENABLED = self._agent
        config.PROJECT_CONTEXT = self._ctx
        config.PROJECT_PROFILE = self._profile
        self.tmp.cleanup()

    @mock.patch("orchestrator.agent_loop.run_agent_loop")
    @mock.patch("orchestrator.implement.plan_task")
    def test_routes_to_ask_and_sets_ask_completed(self, mock_plan, mock_loop):
        mock_plan.return_value = {
            "intent": "answer_question",
            "summary": "Explain X",
            "targets": [],
            "context_chunks": [],
        }
        mock_loop.return_value = {"answer": "Because the code says so."}

        from orchestrator.__main__ import implement

        buf = io.StringIO()
        with mock.patch.object(sys, "stdout", buf):
            out = implement(
                {"id": "t1", "title": "Why X?", "description": "Curious"},
            )
        self.assertTrue(out.get("ask_completed"))
        self.assertEqual(out.get("new_files"), [])
        self.assertEqual(out.get("edits"), [])
        self.assertIn("Because the code says so.", buf.getvalue())
