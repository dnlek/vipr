import json
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from orchestrator import agent_loop
from vipr.pilot import local

EDIT = "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
NEW = "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+y = 1\n"


def git(root, *a):
    return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True, check=True).stdout


@pytest.fixture(autouse=True)
def _tmp_db(monkeypatch, tmp_path):
    """Never touch the real harness.db; any unfaked chat call fails fast (no Ollama)."""
    monkeypatch.setenv("VIPR_HARNESS_DB", str(tmp_path / "env.db"))

    def boom(*a, **k):
        raise AssertionError("unfaked ollama_chat")

    monkeypatch.setattr(agent_loop, "ollama_chat", boom)


def fake_chat(monkeypatch, *patches, side=None, seen=None):
    """Reply with one apply_patch call per patch, then the final JSON."""
    replies = [json.dumps({"tool": "apply_patch", "args": {"patch": p}}) for p in patches]
    replies.append(json.dumps({"done": True}))
    it = iter(replies)

    def chat(history, **kw):
        if seen is not None:
            seen.append((kw, history[0]["content"], history[1]["content"]))
        if side:
            side()
        return next(it)

    monkeypatch.setattr(agent_loop, "ollama_chat", chat)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    (r / "a.py").write_text("x = 1\n")
    (r / "other.py").write_text("z = 1\n")
    cmd = "grep -q 'x = 2' a.py"
    (r / ".vipr.toml").write_text(f'[[cycle.tools]]\nname = "t"\ncommand = "{cmd}"\n')
    git(r, "add", ".")
    git(r, "commit", "-qm", "init")
    return r


def step(files=("a.py",)):
    return SimpleNamespace(id="#1 a", text="set x to 2", files=list(files))


def rows(db, sql):
    return sqlite3.connect(db).execute(sql).fetchall()


def test_pass_returns_diff_and_records_exemplar(repo, tmp_path, monkeypatch):
    db, seen = str(tmp_path / "h.db"), []
    fake_chat(monkeypatch, EDIT, seen=seen)
    embed = lambda t: [[1.0, 0.0]] * len(t)  # noqa: E731
    res = local.run_local(repo, step(), "fix", "local:qwen", db, embed=embed)
    assert res["ok"] and "+x = 2" in res["diff"]
    assert (repo / "a.py").read_text() == "x = 2\n"
    assert seen[0][0]["model"] == "qwen" and seen[0][0]["role"] == "implement"
    assert rows(db, "select ok from outcomes") == [(1,)]
    assert rows(db, "select model, output from calls")[0][0] == "qwen"
    [(text,)] = rows(db, "select text from knowledge where type='exemplar'")
    assert "set x to 2" in text and "+x = 2" in text


def test_fail_restores_only_step_files(repo, tmp_path, monkeypatch):
    db = str(tmp_path / "h.db")
    (repo / ".vipr.toml").write_text('[[cycle.tools]]\nname = "t"\ncommand = "false"\n')
    git(repo, "commit", "-qam", "failing check")
    (repo / "other.py").write_text("z = 2\n")  # unrelated dirty
    (repo / "keep.txt").write_text("mine\n")  # pre-existing untracked

    def other_process():
        (repo / "late.txt").write_text("not ours\n")

    fake_chat(monkeypatch, EDIT, NEW, side=other_process)
    res = local.run_local(repo, step(["a.py", "new.py"]), "fix", "local:qwen", db)
    assert not res["ok"] and res["problems"][0].startswith("t")
    assert (repo / "a.py").read_text() == "x = 1\n"
    assert not (repo / "new.py").exists()
    assert (repo / "other.py").read_text() == "z = 2\n"
    assert (repo / "keep.txt").read_text() == "mine\n"
    assert (repo / "late.txt").exists()
    assert rows(db, "select ok from outcomes") == [(0,)]
    assert rows(db, "select * from knowledge where type='exemplar'") == []


def test_edit_outside_step_files_fails_and_is_not_reverted(repo, tmp_path, monkeypatch):
    # backstop: an edit that bypasses the tool hook is still caught by the status comparison
    fake_chat(monkeypatch, EDIT, side=lambda: (repo / "other.py").write_text("z = 9\n"))
    res = local.run_local(repo, step(), "fix", "local:qwen", str(tmp_path / "h.db"))
    assert not res["ok"] and "other.py" in res["problems"][0]
    assert (repo / "a.py").read_text() == "x = 1\n"


def test_line_suffix_names_the_file(repo, tmp_path, monkeypatch):
    (repo / "a.py").write_text("x = 5\n")
    res = local.run_local(repo, step(["a.py:1-3"]), "fix", "local:q", str(tmp_path / "h.db"))
    assert not res["ok"] and res["problems"][0].startswith("refused")
    assert (repo / "a.py").read_text() == "x = 5\n"


def test_failed_run_restores_suffixed_entry(repo, tmp_path, monkeypatch):
    (repo / ".vipr.toml").write_text('[[cycle.tools]]\nname = "t"\ncommand = "false"\n')
    git(repo, "commit", "-qam", "failing check")
    fake_chat(monkeypatch, EDIT)
    res = local.run_local(repo, step(["a.py:1", "a.py:2,3"]), "fix", "local:q", str(tmp_path / "h"))
    assert not res["ok"] and "outside" not in res["problems"][0]
    assert (repo / "a.py").read_text() == "x = 1\n"


def test_tools_and_patch_paths_enforced_and_tag(repo, tmp_path, monkeypatch):
    other = EDIT.replace("a.py", "other.py")
    seen = []
    replies = iter(
        json.dumps(c)
        for c in (
            {"tool": "run_command", "args": {"command": "touch pwned"}},
            {"tool": "apply_patch", "args": {"patch": other}},
            {"tool": "apply_patch", "args": {"patch": EDIT}},
            {"done": True},
        )
    )

    def chat(history, **kw):
        seen.append(kw["tag"])
        return next(replies)

    monkeypatch.setattr(agent_loop, "ollama_chat", chat)
    res = local.run_local(repo, step(), "fix", "local:q", str(tmp_path / "h.db"))
    assert res["ok"]
    assert not (repo / "pwned").exists()
    assert (repo / "other.py").read_text() == "z = 1\n"
    assert set(seen) == {"local-step"}


@pytest.mark.parametrize("make",["empty", "dirty", "untracked", "outside", "nochecks"])
def test_refuses_before_running(repo, tmp_path, make):
    files = ["a.py"]
    if make == "empty":
        files = []
    elif make == "dirty":
        (repo / "a.py").write_text("x = 5\n")
    elif make == "untracked":
        (repo / "n.py").write_text("1\n")
        files = ["n.py"]
    elif make == "outside":
        files = ["../x.py"]
    elif make == "nochecks":
        (repo / ".vipr.toml").unlink()
    db = tmp_path / "h.db"
    res = local.run_local(repo, step(files), "fix", "local:qwen", str(db))  # boom if chat is called
    assert not res["ok"] and res["problems"][0].startswith("refused")
    assert not db.exists()
    if make == "dirty":
        assert (repo / "a.py").read_text() == "x = 5\n"
