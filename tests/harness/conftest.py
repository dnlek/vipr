import pytest


@pytest.fixture(autouse=True)
def _tmp_harness_db(monkeypatch, tmp_path_factory):
    """Never write the real ~/.local/share/vipr/harness.db from tests."""
    monkeypatch.setenv("VIPR_HARNESS_DB", str(tmp_path_factory.mktemp("hdb") / "harness.db"))
