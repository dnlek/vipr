import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator.tools.search_repo import run as run_search_repo


class TestSearchRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        (self.work_dir / "a.py").write_text("unique_marker_xyz = 1\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_requires_query(self):
        assert "required" in run_search_repo({"query": ""}, work_dir=self.work_dir).lower()

    @patch("orchestrator.tools.search_repo.subprocess.run")
    def test_git_grep_success_short_circuits(self, mock_run):
        mock_run.return_value = subprocess.CompletedProcess(
            ["git", "grep"], 0, stdout="a.py:1:unique_marker_xyz\n", stderr=""
        )
        out = run_search_repo({"query": "unique_marker_xyz"}, work_dir=self.work_dir)
        assert "a.py:1" in out
        mock_run.assert_called()

    @patch("orchestrator.tools.search_repo.subprocess.run")
    def test_falls_back_to_grep_on_git_miss(self, mock_run):
        def side_effect(cmd, **kwargs):
            if cmd[0] == "git":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(
                cmd, 0, stdout="./a.py:1:unique_marker_xyz\n", stderr=""
            )

        mock_run.side_effect = side_effect
        out = run_search_repo({"query": "unique_marker_xyz"}, work_dir=self.work_dir)
        assert "a.py" in out
