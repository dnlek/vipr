import json
import subprocess
import sys

import pytest

from vipr.pilot import claims

CLI_SNIPPET = (
    "import sys; from vipr.pilot.cli import main; "
    "sys.exit(main(sys.argv[1:]))"
)


def _run(root, *args):
    return subprocess.run(
        [sys.executable, "-c", CLI_SNIPPET, *args, str(root)],
        capture_output=True, text=True,
    )


def test_race_exactly_one_claims(tmp_path):
    ps = [
        subprocess.Popen(
            [sys.executable, "-c", CLI_SNIPPET,
             "claim", "207", "--session", f"s{i}", str(tmp_path)],
            stdout=subprocess.PIPE, text=True)
        for i in range(8)
    ]
    outs = [p.communicate()[0].strip() for p in ps]
    assert outs.count("claimed") == 1


def test_dead_pid_claim_is_reclaimed(tmp_path):
    d = tmp_path / ".autopilot" / "claims"
    d.mkdir(parents=True)
    (d / "7.json").write_text(json.dumps({"session": "old", "pid": 2**22 + 12345}))
    assert claims.active(tmp_path) == {}
    assert claims.claim(tmp_path, "7", "new") is True
    assert claims.active(tmp_path)["7"]["session"] == "new"


def test_release_then_claim(tmp_path):
    assert claims.claim(tmp_path, "1", "a") is True
    assert claims.claim(tmp_path, "1", "b") is False
    claims.release(tmp_path, "1")
    assert claims.claim(tmp_path, "1", "b") is True


def test_unknown_backend_errors(tmp_path):
    (tmp_path / ".autopilot").mkdir()
    (tmp_path / ".autopilot" / "config.json").write_text('{"claims": {"backend": "nope"}}')
    with pytest.raises(claims.ClaimError):
        claims.claim(tmp_path, "1", "a")
    assert _run(tmp_path, "claims").returncode == 1


def test_cli_claims_lists_active(tmp_path):
    _run(tmp_path, "claim", "5", "--session", "x")
    r = _run(tmp_path, "claims")
    assert r.returncode == 0 and "5" in json.loads(r.stdout)
    assert _run(tmp_path, "release", "5").returncode == 0
    assert json.loads(_run(tmp_path, "claims").stdout) == {}
