import subprocess
from pathlib import Path

from vipr.release import main


def git(repo, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
                          cwd=repo, check=True, capture_output=True, text=True).stdout


def mkrepo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.1.0"\n')
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## 2026-01-01\n\n- first thing\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "feat: first")
    return repo


def stub_gh(tmp_path, monkeypatch) -> Path:
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "gh.log"
    gh = bin_ / "gh"
    gh.write_text(f'#!/bin/sh\necho "$@" >> {log}\ncat >> {log}\n')
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:/usr/bin:/bin")
    return log


def test_dry_run(tmp_path, monkeypatch, capsys):
    repo = mkrepo(tmp_path)
    monkeypatch.chdir(repo)
    head = git(repo, "rev-parse", "HEAD")
    assert main(["0.2.0"]) == 0
    out = capsys.readouterr().out
    assert "v0.2.0" in out
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "tag") == ""


def test_real_run(tmp_path, monkeypatch):
    repo = mkrepo(tmp_path)
    log = stub_gh(tmp_path, monkeypatch)
    monkeypatch.chdir(repo)
    assert main(["v0.2.0", "--publish"]) == 0
    assert 'version = "0.2.0"' in (repo / "pyproject.toml").read_text()
    assert git(repo, "tag").strip() == "v0.2.0"
    assert git(repo, "log", "-1", "--format=%s").strip() == "release v0.2.0"
    assert "release create v0.2.0 --notes-file -" in log.read_text()
    assert "## v0.2.0" in log.read_text()


def test_tag_only_makes_tag_without_gh(tmp_path, monkeypatch):
    repo = mkrepo(tmp_path)
    monkeypatch.chdir(repo)
    gh_log = stub_gh(tmp_path, monkeypatch)
    assert main(["0.2.0", "--tag-only"]) == 0
    assert git(repo, "tag").strip() == "v0.2.0"
    assert git(repo, "log", "-1", "--format=%s").strip() == "release v0.2.0"
    assert not gh_log.exists()


def test_dirty_and_bad_version(tmp_path, monkeypatch):
    repo = mkrepo(tmp_path)
    monkeypatch.chdir(repo)
    (repo / "junk").write_text("x")
    assert main(["0.2.0", "--publish"]) != 0
    assert git(repo, "tag") == ""
    assert main(["abc"]) == 2
