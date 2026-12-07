import subprocess
from pathlib import Path

from vipr.release_notes import notes


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _commit(repo: Path, text: str, msg: str) -> None:
    (repo / "CHANGELOG.md").write_text(text)
    _git(repo, "add", "CHANGELOG.md")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", msg)


FIRST = "# Changelog\n\n## 2026-01-01\n\n- old one\n- old two\n"
SECOND = (
    "# Changelog\n\n## 2026-02-02\n\n- new a\n\n## 2026-01-01\n\n"
    "- old one\n- old two\n- new b\n"
)


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _commit(tmp_path, FIRST, "first")
    _git(tmp_path, "tag", "v1")
    _commit(tmp_path, SECOND, "second")
    return tmp_path


def test_only_second_commit_bullets_with_dates(tmp_path: Path) -> None:
    out = notes(_repo(tmp_path), "v1", "v2")
    assert out == "## v2\n\n### 2026-02-02\n- new a\n\n### 2026-01-01\n- new b\n"


def test_no_prev_tag_returns_all(tmp_path: Path) -> None:
    out = notes(_repo(tmp_path), None, None)
    assert out == (
        "### 2026-02-02\n- new a\n\n### 2026-01-01\n- old one\n- old two\n- new b\n"
    )
