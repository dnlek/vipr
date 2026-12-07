import json
import subprocess
from pathlib import Path

from vipr.pilot.claims import GitBackend


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _clones(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "bare.git"
    _git("init", "--bare", str(bare), cwd=tmp_path)
    c1, c2 = tmp_path / "c1", tmp_path / "c2"
    _git("clone", str(bare), str(c1), cwd=tmp_path)
    for c in (c1,):
        _git("config", "user.name", "t", cwd=c)
        _git("config", "user.email", "t@t", cwd=c)
    _git("checkout", "-b", "main", cwd=c1)
    _git("commit", "--allow-empty", "-m", "init", cwd=c1)
    _git("push", "origin", "HEAD", cwd=c1)
    _git("clone", "-b", "main", str(bare), str(c2), cwd=tmp_path)
    _git("config", "user.name", "t", cwd=c2)
    _git("config", "user.email", "t@t", cwd=c2)
    return c1, c2


def test_second_clone_loses_until_release(tmp_path):
    c1, c2 = _clones(tmp_path)
    b1, b2 = GitBackend(c1), GitBackend(c2)
    assert b1.claim("#1 a", "s1") is True
    assert b2.claim("#1 a", "s2") is False
    assert (
        not (c2 / ".autopilot/claims/#1 a.json").exists()
        or "s1" in json.loads((c2 / ".autopilot/claims/#1 a.json").read_text())["session"]
    )
    assert b1.active()["#1 a"]["session"] == "s1"
    b1.release("#1 a")
    assert b2.claim("#1 a", "s2") is True


def test_lost_race_rolls_back_local_claim(tmp_path, monkeypatch):
    c1, c2 = _clones(tmp_path)
    assert GitBackend(c1).claim("#1 a", "s1") is True
    b2 = GitBackend(c2)
    real = b2._git
    # hide c1's claim from c2's first (pre-claim) pull so the push path decides
    monkeypatch.setattr(
        b2,
        "_git",
        lambda *a: (
            True
            if a == ("pull", "--rebase") and not hasattr(b2, "_n") and not setattr(b2, "_n", 1)
            else real(*a)
        ),
    )
    assert b2.claim("#1 a", "s2") is False
    assert (
        not (c2 / ".autopilot/claims/#1 a.json").exists()
        or json.loads((c2 / ".autopilot/claims/#1 a.json").read_text())["session"] == "s1"
    )
