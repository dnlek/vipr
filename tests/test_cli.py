"""review_plan switch: ``--no-review-plan`` and ``[review] plan_enabled``."""

from pathlib import Path

import pytest

from vipr.cli import parse_orchestrator_args


@pytest.fixture(autouse=True)
def _no_user_config(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestrator.config.user_vipr_config_path", lambda: tmp_path / "none.toml")


def _parse(work: Path, *extra: str):
    return parse_orchestrator_args(["--work-dir", str(work), *extra])


def test_default_true(tmp_path):
    assert _parse(tmp_path).review_plan is True


def test_flag_disables(tmp_path):
    assert _parse(tmp_path, "--no-review-plan").review_plan is False


def test_toml_disables(tmp_path):
    (tmp_path / ".vipr.toml").write_text("[review]\nplan_enabled = false\n")
    assert _parse(tmp_path).review_plan is False


def test_toml_true_flag_wins(tmp_path):
    (tmp_path / ".vipr.toml").write_text("[review]\nplan_enabled = true\n")
    assert _parse(tmp_path).review_plan is True
    assert _parse(tmp_path, "--no-review-plan").review_plan is False


def test_max_usd_flag(tmp_path):
    assert _parse(tmp_path).max_usd is None
    assert _parse(tmp_path, "--max-usd", "1.5").max_usd == 1.5
