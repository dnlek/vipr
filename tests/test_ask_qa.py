import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config


class TestRunAskQa(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self._work = config.WORK_DIR
        self._ctx = config.PROJECT_CONTEXT
        self._profile = config.PROJECT_PROFILE
        config.WORK_DIR = self.work_dir
        config.PROJECT_CONTEXT = ""
        config.PROJECT_PROFILE = None

    def tearDown(self):
        config.WORK_DIR = self._work
        config.PROJECT_CONTEXT = self._ctx
        config.PROJECT_PROFILE = self._profile
        self.tmp.cleanup()

    @patch("orchestrator.agent_loop.run_agent_loop")
    def test_prints_answer_to_stdout(self, mock_loop):
        mock_loop.return_value = {"answer": "Because tests say so."}
        from orchestrator.__main__ import run_ask_qa

        buf = io.StringIO()
        with patch.object(sys, "stdout", buf):
            run_ask_qa([{"id": "t1", "title": "Why?", "description": "details"}])
        self.assertEqual(buf.getvalue().strip(), "Because tests say so.")

    @patch("orchestrator.agent_loop.run_agent_loop")
    def test_separator_between_two_tasks(self, mock_loop):
        mock_loop.side_effect = [
            {"answer": "first"},
            {"answer": "second"},
        ]
        from orchestrator.__main__ import run_ask_qa

        buf = io.StringIO()
        with patch.object(sys, "stdout", buf):
            run_ask_qa(
                [
                    {"id": "a", "title": "Q1", "description": ""},
                    {"id": "b", "title": "Q2", "description": ""},
                ],
            )
        out = buf.getvalue()
        self.assertIn("first", out)
        self.assertIn("second", out)
        self.assertIn("\n---\n", out)
