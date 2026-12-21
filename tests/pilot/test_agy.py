import json
import stat
import sys

from vipr.pilot.agy import quota, run_agy
from vipr.pilot.cli import main as pilot_main

OK = {"status": "SUCCESS", "response": "done", "usage": {"input_tokens": 11, "output_tokens": 7}}


def fake_agy(tmp_path, monkeypatch, out="", rc=0, err="", sleep=0):
    """Fake `agy` on PATH: dumps argv as JSON to argv.json, prints `out`."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "agy"
    exe.write_text(
        f"#!{sys.executable}\nimport json, sys, time\n"
        f"json.dump(sys.argv[1:], open({str(tmp_path / 'argv.json')!r}, 'w'))\n"
        f"time.sleep({sleep})\n"
        f"sys.stderr.write({err!r})\nsys.stdout.write({out!r})\nsys.exit({rc})\n"
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(bindir))
    return lambda: json.loads((tmp_path / "argv.json").read_text())


def proj(tmp_path, cfg=None):
    root = tmp_path / "proj"
    (root / ".autopilot").mkdir(parents=True)
    if cfg is not None:
        (root / ".autopilot" / "config.json").write_text(json.dumps(cfg))
    return root


def arg(argv, flag):
    return argv[argv.index(flag) + 1]


def test_success_argv_and_fields(tmp_path, monkeypatch):
    argv = fake_agy(tmp_path, monkeypatch, out=json.dumps(OK), err="warn\n")
    r = run_agy(proj(tmp_path), "do the thing")
    assert r == {
        "ok": True, "model": "claude-sonnet-5-5-medium", "report": "done",
        "denied": [], "tokens_in": 11, "tokens_out": 7, "error": None,
    }
    a = argv()
    assert arg(a, "--model") == "claude-sonnet-5-5-medium"
    assert arg(a, "--mode") == "accept-edits"
    assert arg(a, "--output-format") == "json"
    allow = json.loads(arg(a, "--settings"))["permissions"]["allow"]
    assert allow == ["command(pytest)", "command(uv run pytest)",
                     "command(npx vitest)", "command(npx tsc)"]
    p = arg(a, "-p")
    assert "do the thing" in p and "Do not commit" in p and "name: code-writer" not in p
    assert "--dangerously-skip-permissions" not in a


def test_config_allow_and_model_and_arg_override(tmp_path, monkeypatch):
    argv = fake_agy(tmp_path, monkeypatch, out=json.dumps(OK))
    root = proj(tmp_path, {"agy": {"allow": ["make"], "model": "gemini-x"}})
    r = run_agy(root, "s")
    assert r["model"] == "gemini-x" and arg(argv(), "--model") == "gemini-x"
    assert json.loads(arg(argv(), "--settings"))["permissions"]["allow"] == ["command(make)"]
    assert run_agy(root, "s", model="claude-opus-5-5")["model"] == "claude-opus-5-5"


def test_denied_actions_not_ok(tmp_path, monkeypatch):
    out = json.dumps({**OK, "denied_actions": ["rm -rf x"]})
    fake_agy(tmp_path, monkeypatch, out=out)
    r = run_agy(proj(tmp_path), "s")
    assert not r["ok"] and r["denied"] == ["rm -rf x"]


def test_empty_response_not_ok(tmp_path, monkeypatch):
    fake_agy(tmp_path, monkeypatch, out=json.dumps({**OK, "response": ""}))
    r = run_agy(proj(tmp_path), "s")
    assert not r["ok"] and r["error"]


def test_nonzero_exit_not_ok(tmp_path, monkeypatch):
    fake_agy(tmp_path, monkeypatch, out=json.dumps(OK), rc=1, err="boom")
    r = run_agy(proj(tmp_path), "s")
    assert not r["ok"] and r["error"]


def test_non_success_status_not_ok(tmp_path, monkeypatch):
    fake_agy(tmp_path, monkeypatch, out=json.dumps({**OK, "status": "ERROR"}))
    assert not run_agy(proj(tmp_path), "s")["ok"]


def test_junk_output_not_ok(tmp_path, monkeypatch):
    fake_agy(tmp_path, monkeypatch, out="not json")
    r = run_agy(proj(tmp_path), "s")
    assert not r["ok"] and r["error"]


def test_timeout_not_ok(tmp_path, monkeypatch):
    fake_agy(tmp_path, monkeypatch, out=json.dumps(OK), sleep=5)
    r = run_agy(proj(tmp_path), "s", timeout=0.3)
    assert not r["ok"] and "timeout" in r["error"]


def test_no_binary_not_ok(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    r = run_agy(proj(tmp_path), "s")
    assert not r["ok"] and r["error"]


USAGE = (
    "Gemini Models\tWeekly Limit Remaining\t3%\n"
    "Gemini Models\tFive Hour Limit Remaining\t40%\t2h\n"
    "Claude and GPT models\tWeekly Limit Remaining\t80%\n"
    "Claude and GPT models\tFive Hour Limit Remaining\t100%\n"
)


def fake_agy2(tmp_path, monkeypatch, usage=USAGE, run_out=None, run_rc=0, usage_sleep=0):
    """Fake agy: `usage` prints `usage`; else records argv in ran.json, prints run_out."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "agy"
    exe.write_text(
        f"#!{sys.executable}\nimport json, sys, time\n"
        f"if sys.argv[1:] == ['usage']:\n    time.sleep({usage_sleep})\n"
        f"    sys.stdout.write({usage!r})\n    sys.exit(0)\n"
        f"json.dump(sys.argv[1:], open({str(tmp_path / 'ran.json')!r}, 'w'))\n"
        f"sys.stdout.write({json.dumps(run_out or OK)!r})\nsys.exit({run_rc})\n"
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(bindir))
    return tmp_path / "ran.json"


def test_quota_pool_lowest(tmp_path, monkeypatch):
    fake_agy2(tmp_path, monkeypatch)
    assert quota("gemini-3-pro") == 3
    assert quota("claude-sonnet-5-5-low") == 80


def test_quota_unknown(tmp_path, monkeypatch):
    fake_agy2(tmp_path, monkeypatch, usage="garbage\nno tabs here\n")
    assert quota("claude-opus-5-5") is None


def test_quota_timeout_is_none(tmp_path, monkeypatch):
    fake_agy2(tmp_path, monkeypatch, usage_sleep=2)
    assert quota("claude-opus-5-5", timeout=0.3) is None


def test_quota_no_binary(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert quota("claude-opus-5-5") is None


def todo_proj(tmp_path, cfg=None):
    root = proj(tmp_path, cfg)
    (root / "todo.md").write_text(
        "1. [ ] **#7 — thing** (S; 2026-12-21; Daniel).\n"
        "   a. [ ] **do it** (S; sonnet): make the file.\n"
    )
    return root


def test_cli_low_gemini_blocked_claude_runs(tmp_path, monkeypatch, capsys):
    ran = fake_agy2(tmp_path, monkeypatch)
    root = todo_proj(tmp_path)
    assert pilot_main(["agy", "#7 a", "--model", "gemini-3-pro", str(root)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["error"] == "quota 3%" and not ran.exists()
    assert pilot_main(["agy", "#7 a", "--model", "claude-opus-5-5", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True and ran.exists()
    assert "make the file" in arg(json.loads(ran.read_text()), "-p")


def test_cli_min_quota_config(tmp_path, monkeypatch, capsys):
    ran = fake_agy2(tmp_path, monkeypatch)
    root = todo_proj(tmp_path, {"agy": {"min_quota_pct": 90}})
    assert pilot_main(["agy", "#7 a", "--model", "claude-opus-5-5", str(root)]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "quota 80%" and not ran.exists()


def test_cli_junk_usage_runs(tmp_path, monkeypatch, capsys):
    fake_agy2(tmp_path, monkeypatch, usage="junk")
    root = todo_proj(tmp_path)
    assert pilot_main(["agy", "#7 a", str(root)]) == 0


def test_cli_failed_run_exit_1(tmp_path, monkeypatch, capsys):
    fake_agy2(tmp_path, monkeypatch, run_out={"status": "SUCCESS", "response": ""})
    root = todo_proj(tmp_path)
    assert pilot_main(["agy", "#7 a", str(root)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_cli_unknown_id_and_usage(tmp_path, monkeypatch, capsys):
    fake_agy2(tmp_path, monkeypatch)
    root = todo_proj(tmp_path)
    assert pilot_main(["agy", "#9 z", str(root)]) == 2
    assert pilot_main(["agy"]) == 2
