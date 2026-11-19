import subprocess
import tempfile
import unittest
from pathlib import Path

from orchestrator.tools.apply_patch import run as run_apply_patch


def _git_init_commit(work: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=work, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=work, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=work, check=True)


class TestApplyPatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_patch_modifies_file(self):
        _git_init_commit(self.work)
        f = self.work / "mod.py"
        f.write_text("a = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "mod.py"], cwd=self.work, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "init"], cwd=self.work, check=True, capture_output=True
        )
        f.write_text("a = 2\n", encoding="utf-8")
        diff = subprocess.run(
            ["git", "diff"], cwd=self.work, capture_output=True, text=True, check=True
        ).stdout
        subprocess.run(["git", "checkout", "--", "mod.py"], cwd=self.work, check=True)

        r = run_apply_patch({"patch": diff}, work_dir=self.work)
        self.assertIn("successfully", r.lower(), msg=r)
        self.assertEqual(f.read_text(encoding="utf-8"), "a = 2\n")

    def test_rejects_escape_path(self):
        _git_init_commit(self.work)
        (self.work / "x.py").write_text("1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.work, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "init"], cwd=self.work, check=True, capture_output=True
        )
        bad = (
            "--- a/x.py\n"
            "+++ b/../outside.py\n"
            "@@ -1,1 +1,1 @@\n"
            "-1\n"
            "+2\n"
        )
        r = run_apply_patch({"patch": bad}, work_dir=self.work)
        self.assertTrue(r.startswith("Error:"), msg=r)

    def test_empty_patch(self):
        r = run_apply_patch({"patch": "   "}, work_dir=self.work)
        self.assertIn("Error:", r)
