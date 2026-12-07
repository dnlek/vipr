import json
import stat
import sys
from pathlib import Path

import pytest

from vipr.pilot.claims import ClaimError, GithubBackend, backend

STUB = f"""#!{sys.executable}
import json, os, sys
a = sys.argv[1:]
p = os.environ["GH_STATE"]
s = json.load(open(p))
if a[:2] == ["api", "user"]:
    print("me")
elif a[:2] == ["issue", "view"]:
    print(json.dumps({{"assignees": [{{"login": u}} for u in s["assignees"]]}}))
elif a[:2] == ["issue", "edit"]:
    i = 3
    while i < len(a):
        v = "me" if a[i + 1] == "@me" else a[i + 1]
        f = a[i]
        k = "assignees" if "assignee" in f else "labels"
        if f.startswith("--add") and v not in s[k]:
            s[k].append(v)
        if f.startswith("--remove") and v in s[k]:
            s[k].remove(v)
        i += 2
    json.dump(s, open(p, "w"))
else:
    sys.exit(1)
"""


@pytest.fixture
def gh(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "gh"
    exe.write_text(STUB)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"assignees": [], "labels": []}))
    monkeypatch.setenv("PATH", f"{bindir}:{__import__('os').environ['PATH']}")
    monkeypatch.setenv("GH_STATE", str(state))
    root = tmp_path / "repo"
    (root / ".autopilot").mkdir(parents=True)
    (root / ".autopilot" / "idmap.json").write_text(json.dumps({"#207": 42}))
    (root / ".autopilot" / "config.json").write_text(json.dumps({"claims": {"backend": "github"}}))
    return root, state


def _state(state: Path) -> dict:
    return json.loads(state.read_text())


def test_claim_free_issue(gh):
    root, state = gh
    b = backend(root)
    assert isinstance(b, GithubBackend)
    assert b.claim("#207 h", "s1") is True
    assert _state(state) == {"assignees": ["me"], "labels": ["in-progress"]}
    assert b.active()["#207 h"]["session"] == "s1"


def test_claim_held_by_other(gh):
    root, state = gh
    state.write_text(json.dumps({"assignees": ["bob"], "labels": []}))
    assert GithubBackend(root).claim("#207 h", "s1") is False
    assert _state(state)["assignees"] == ["bob"]
    assert GithubBackend(root).active() == {}


def test_release_removes_both(gh):
    root, state = gh
    b = GithubBackend(root)
    b.claim("#207 h", "s1")
    b.release("#207 h")
    assert _state(state) == {"assignees": [], "labels": []}
    assert b.active() == {}


def test_item_missing_from_idmap(gh):
    root, _ = gh
    with pytest.raises(ClaimError):
        GithubBackend(root).claim("#999 a", "s1")
