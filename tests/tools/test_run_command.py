import tempfile
import unittest
from pathlib import Path

from orchestrator import config
from orchestrator.tools.run_command import run as run_run_command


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
        result = run_run_command({"cmd": "echo hi"}, work_dir=self.work_dir)
        assert "disabled" in result.lower()

    def test_enabled_runs_command(self):
        config.AGENT_ALLOW_RUN_COMMAND = True
        result = run_run_command({"cmd": "echo hello_world"}, work_dir=self.work_dir)
        assert "hello_world" in result

    def test_empty_cmd_error(self):
        config.AGENT_ALLOW_RUN_COMMAND = True
        result = run_run_command({"cmd": ""}, work_dir=self.work_dir)
        assert "Error" in result
