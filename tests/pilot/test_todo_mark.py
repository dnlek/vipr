import threading

from vipr.pilot import cli
from vipr.pilot.todo import append_item, mark, parse

T = "2026-12-01"


def _todo(n: int) -> str:
    out = ["## #5 Many steps"]
    out += [f"   {chr(97 + i)}. [ ] **Step {i}** (S; sonnet)" for i in range(n)]
    out.append("## #6 Other")
    out.append("   a. [ ] **Other** (S; sonnet)")
    return "\n".join(out) + "\n"


def test_concurrent_marks_all_land(tmp_path):
    (tmp_path / "todo.md").write_text(_todo(20))
    ts = [threading.Thread(target=mark, args=(tmp_path, "#5", chr(97 + i), "x")) for i in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    items = parse((tmp_path / "todo.md").read_text(), T)
    assert [s.status for s in items[0].steps] == ["x"] * 20
    assert items[1].steps[0].status == " "  # same letter in another item untouched


def test_mark_dash_form_and_missing(tmp_path, capsys):
    (tmp_path / "todo.md").write_text("## #1 x\n- [ ] **a. Name** (S)\n")
    assert cli.main(["mark", "1", "a", "~", str(tmp_path)]) == 0
    assert "- [~] **a. Name**" in (tmp_path / "todo.md").read_text()
    assert cli.main(["mark", "9", "a", "x", str(tmp_path)]) != 0
    assert cli.main(["mark", "1", "z", "x", str(tmp_path)]) != 0


def test_append_item_via_cli(tmp_path):
    (tmp_path / "todo.md").write_text("## #1 x\n")
    src = tmp_path / "new.txt"
    src.write_text("## #2 New\n   a. [ ] **Go** (S)\n")
    assert cli.main(["add", str(src), str(tmp_path)]) == 0
    append_item(tmp_path, "## #3 Third")
    want = "## #1 x\n## #2 New\n   a. [ ] **Go** (S)\n## #3 Third\n"
    assert (tmp_path / "todo.md").read_text() == want
