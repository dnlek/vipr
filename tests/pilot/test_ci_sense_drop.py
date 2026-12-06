"""#206 c: `vipr pilot sense ci` only writes sense/ci.json, never todo.md, and says so."""

import subprocess

from vipr.pilot.cli import main


def test_sense_ci_writes_json_and_says_todo_untouched(tmp_path, capsys):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/pr-review-status.yml").write_text("name: x\n")
    todo = "# T\n\n1. [ ] **#1 - a** (S)\n   a. [ ] x (S; sonnet)\n"
    (tmp_path / "todo.md").write_text(todo)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    assert main(["sense", "ci", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("static 1")
    assert "not planned" in out and "todo.md" in out
    assert "ci-no-test-workflow" in (tmp_path / ".autopilot/sense/ci.json").read_text()
    assert (tmp_path / "todo.md").read_text() == todo
