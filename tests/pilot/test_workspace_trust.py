# ruff: noqa: E501
"""Trust gate: Claude Code ignores .claude/settings.json allow rules until the workspace dialog is accepted."""

import json
import re

import pytest

from vipr.pilot import view
from vipr.pilot.gates import permgate

MSG = "workspace not trusted: run claude once in "


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "proj"
    (r / ".autopilot").mkdir(parents=True)
    return r


def _trust(home, root, value):
    (home / ".claude.json").write_text(json.dumps({"projects": {str(root.resolve()): {"hasTrustDialogAccepted": value}}}))


def test_untrusted_emits_gate_line(home, root):
    _trust(home, root, False)
    out = permgate(root, "2026-01-01", 0)
    assert out == [f"{MSG}{root.resolve()} and accept the dialog"]


def test_trusted_emits_nothing(home, root):
    _trust(home, root, True)
    assert permgate(root, "2026-01-01", 0) == []


def test_missing_file_or_entry_is_not_flagged(home, root):
    assert permgate(root, "2026-01-01", 0) == []
    (home / ".claude.json").write_text(json.dumps({"projects": {}}))
    assert permgate(root, "2026-01-01", 0) == []


def test_idle_line_shows_trust_reason_not_denied_cd(home, root, monkeypatch):
    monkeypatch.setattr(view, "_pgrep", lambda: True)
    (root / "todo.md").write_text("# todo\n")
    (root / ".autopilot" / "why-idle").write_text("12:00 permission denied: cd\n")
    _trust(home, root, False)
    o = re.sub(r"\x1b\[[0-9;]*m", "", view.hubline(root, 1000))
    assert MSG in o
    assert "permission denied: cd" not in o
