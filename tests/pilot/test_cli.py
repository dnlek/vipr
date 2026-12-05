# ruff: noqa: E501
"""vipr pilot: parser, state output, run loop post-pass behaviour (sleeps injected)."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.pilot.test_claude import STREAM
from tests.pilot.test_loop import TODO, Events, Fake
from vipr.pilot import cli
from vipr.pilot.cli import main, parse, run
from vipr.pilot.loop import Config

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "todo.md").write_text(TODO)
    (tmp_path / ".autopilot").mkdir()
    for c in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
        subprocess.run(["git", *c], cwd=tmp_path, check=True)
    for k in ("ON_IDLE", "ONCE", "HUB", "IDLE_SLEEP", "AP_RELOAD", "RC", "CONT"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path


def run_loop(repo, out="AUTOPILOT: WORKED", **cfg_kw):
    sleeps, say = [], []
    cfg = Config(root=repo, **cfg_kw)
    h = Fake(repo, out)
    rc = run(cfg, h, Events(), sleep=sleeps.append, say=say.append, reexec=lambda: None, session=lambda p: say.append(f"session {p}"))
    return rc, h, sleeps, say


def test_parse_options_and_env_defaults(monkeypatch):
    monkeypatch.setenv("FIVE_CAP", "70")
    sub, cfg, _ex = parse(["loop", "--once", "--on-idle", "wait", "--week-cap", "50", "--rc=foo", "--continue", "--budget", "2", "/x"])
    assert (sub, cfg.once, cfg.on_idle, cfg.week_cap, cfg.five_cap, cfg.rc, cfg.cont, cfg.budget, cfg.root) == ("", True, "wait", 50, 70, "foo", True, 2, Path("/x"))
    assert parse([])[0] == "hub"
    assert parse(["tasks", "--watch"])[2]["watch"] is True


def test_main_errors(capsys):
    assert main(["--bogus"]) == 2
    assert main(["--model"]) == 2
    assert main(["-h"]) == 0
    assert main(["loop", "/nonexistent-dir-xyz"]) == 1


def test_state_prints_pipeline_json(repo, capsys, monkeypatch):
    monkeypatch.setenv("STATE_TODAY", "2026-12-01")
    assert main(["state", str(repo)]) == 0
    got = json.loads(capsys.readouterr().out)
    assert {"slots", "running", "queue", "blocked", "usage", "log"} <= set(got)


def test_loop_once_with_fake_claude(repo, tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "stream.jsonl").write_text(STREAM)
    fake = bindir / "claude"
    fake.write_text(f"#!/bin/sh\ncat {tmp_path}/stream.jsonl\nexit 3\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    sleeps = []
    assert main(["loop", "--once", str(repo)], sleep=sleeps.append) == 0
    assert "AUTOPILOT: WORKED" in (repo / ".autopilot/runner.log").read_text()
    assert sleeps == [5]  # WORKED sleep; --once breaks before the rc!=0 sleep
    assert not (repo / ".autopilot/loop.pid").exists()


def test_once_without_loop_is_usage_error_and_ticks_nothing(repo, monkeypatch, capsys):
    ticks, started = [], []
    monkeypatch.setattr(cli, "pass_once", lambda *a, **k: ticks.append(1))
    monkeypatch.setattr("vipr.pilot.hub.hub", lambda *a, **k: started.append(a) or 0)
    assert main(["--once", str(repo)], harness=Fake(repo, "AUTOPILOT: WORKED"), sleep=lambda s: None) == 2
    assert "use vipr pilot loop --once" in capsys.readouterr().err
    assert ticks == [] and started == []


def test_once_env_without_loop_is_usage_error(repo, monkeypatch):
    monkeypatch.setenv("ONCE", "1")
    assert main([str(repo)]) == 2


def test_bare_is_hub():
    assert cli.parse(["."])[0] == "hub"


def test_on_idle_quit_exits_after_one_idle_tick(repo):
    rc, h, sleeps, say = run_loop(repo, out="AUTOPILOT: IDLE", on_idle="quit")
    assert (rc, len(h.prompts), sleeps) == (0, 1, [])
    assert "idle" in say[-1]


def test_on_idle_ask_without_gates_quits(repo):
    _, h, _, say = run_loop(repo, out="AUTOPILOT: IDLE", on_idle="ask")
    assert len(h.prompts) == 1 and "nothing to do" in say[-1]


def test_on_idle_ask_opens_approve_then_stops_while_gates_open(repo):
    (repo / ".autopilot/gates").mkdir()
    (repo / ".autopilot/gates/g.md").write_text("---\nkind: permission\n---\n")
    _, _h, _, say = run_loop(repo, out="AUTOPILOT: IDLE", on_idle="ask")
    assert "session /approve" in say and "gates still open; stopping" in say[-1]


def test_on_idle_wait_sleeps_idle_sleep_then_stop_file_ends(repo):
    sleeps = []
    cfg = Config(root=repo, on_idle="wait", idle_sleep=77)
    h = Fake(repo, "AUTOPILOT: IDLE")
    run(cfg, h, Events(), sleep=lambda n: (sleeps.append(n), (repo / ".autopilot/STOP").touch()), say=lambda m: None, reexec=lambda: None)
    assert sleeps == [77] and len(h.prompts) == 1


def test_hub_gates_go_through_frontend_once_per_distinct_set(repo):
    (repo / ".autopilot/gates").mkdir()
    (repo / ".autopilot/gates/g1.md").write_text("---\nkind: approve\n---\n")
    (repo / ".autopilot/gates/1-a.md").write_text("---\nkind: needs user\n---\n")  # what the idle pass would write itself
    seen, sleeps = [], []

    class FE:
        def notify(self, line):
            pass

        def gates(self, items):
            seen.append(items)

    def sleep(n):
        sleeps.append(n)
        if len(sleeps) == 2:
            (repo / ".autopilot/STOP").touch()

    cfg = Config(root=repo, on_idle="wait", hub=True, idle_sleep=1)
    run(cfg, Fake(repo, "AUTOPILOT: IDLE"), Events(), sleep=sleep, say=lambda m: None, reexec=lambda: None, idle_set=True, frontend=FE())
    assert len(sleeps) == 2 and seen == [["1-a.md:kind: needs user", "g1.md:kind: approve"]]


def test_limit_error_sleeps_limit_sleep(repo):
    _, _, sleeps, _ = run_loop(repo, out="usage limit reached", limit_sleep=99, once=True)
    assert sleeps == [99]


def test_stop_line_without_stop_file_sleeps_60_default(repo):
    _, _, sleeps, _ = run_loop(repo, out="AUTOPILOT: STOP", once=True, on_idle="quit")
    assert sleeps == [60]


def test_cap_pause_once_exits_without_ticking(repo):
    (repo / ".autopilot/usage.json").write_text(json.dumps({"five_hour": {"utilization": 0.95, "resetsAt": 4102444800}}))
    rc, h, sleeps, say = run_loop(repo, once=True)
    assert (rc, h.prompts, sleeps) == (0, [], []) and "paused" in say[-1]


def test_cap_pause_force_sleep_stops_on_force(repo):
    (repo / ".autopilot/usage.json").write_text(json.dumps({"five_hour": {"utilization": 0.95, "resetsAt": 4102444800}}))
    n = []
    cfg = Config(root=repo)
    run(cfg, Fake(repo), Events(), sleep=lambda s: (n.append(s), (repo / ".autopilot/STOP").touch()), say=lambda m: None, reexec=lambda: None)
    assert n == [5]


def test_loop_pid_refuses_second_loop_and_cleans_up(repo):
    (repo / ".autopilot/loop.pid").write_text(f"{os.getppid()}\n")  # live pid that is not us
    ev = Events()
    h = Fake(repo)
    assert run(Config(root=repo, once=True), h, ev, sleep=lambda n: None, say=lambda m: None) == 0
    assert h.prompts == [] and "already running" in ev.lines[0]
    (repo / ".autopilot/loop.pid").write_text("99999999\n")  # dead pid: take over, remove on exit
    run(Config(root=repo, once=True), h, ev, sleep=lambda n: None, say=lambda m: None)
    assert len(h.prompts) == 1 and not (repo / ".autopilot/loop.pid").exists()


def test_reload_when_pilot_file_changes(repo, monkeypatch):
    mt = iter([1.0, 2.0, 2.0, 2.0])
    monkeypatch.setattr(cli, "_mtime", lambda: next(mt))
    monkeypatch.setattr(cli, "_syntax_ok", lambda: True)
    called = []
    ev = Events()
    run(Config(root=repo, once=True), Fake(repo), ev, sleep=lambda n: None, say=lambda m: None, reexec=lambda: called.append(1))
    assert called == [1] and any("reload" in line for line in ev.lines)


def test_on_idle_ask_with_starved_step_opens_approve(repo):
    (repo / "todo.md").write_text(TODO.replace("a. [ ]", "a. [~]"))
    _, _h, _, say = run_loop(repo, out="AUTOPILOT: IDLE", on_idle="ask", once=True)
    assert "session /approve" in say and not any("nothing to do" in m for m in say)


def test_upkeep_subcommands_print_helper_output(repo, capsys):
    assert main(["tidy", str(repo)]) == 0 and capsys.readouterr().out == "0 changes\n"
    assert main(["reorder", str(repo)]) == 0 and capsys.readouterr().out == "0 applied, 0 rejected\n"
    assert main(["gitscan", str(repo)]) == 0 and capsys.readouterr().out == ""
    assert main(["sense", "nope", str(repo)]) == 1 and "no sensor nope" in capsys.readouterr().err
    assert main(["sense"]) == 2


def test_main_view_subcommands(repo, capsys, monkeypatch):
    monkeypatch.setenv("HUBLINE_NOW", "1000")
    monkeypatch.setattr("vipr.pilot.view._pgrep", lambda: False)
    assert parse(["hubline", str(repo)])[0] == "hubline"
    assert main(["hubline", str(repo)]) == 0
    assert capsys.readouterr().out == "\x1b[31m■ no loop: run autopilot\x1b[0m\n"
    assert main(["board", str(repo)]) == 0
    assert capsys.readouterr().out == ".autopilot/board.html\n"
    assert "<h2>Done " in (repo / ".autopilot/board.html").read_text()
    assert main(["starved", str(repo)]) == 0
    capsys.readouterr()


def test_rc_default_on_and_opt_out(monkeypatch):
    from vipr.pilot.loop import claude_cmd

    monkeypatch.delenv("RC", raising=False)
    cfg = parse([])[1]
    assert cfg.rc == "1"
    assert claude_cmd(cfg, "/approve")[:3] == ["claude", "--remote-control", f"autopilot-{cfg.root.resolve().name}"]
    off = parse(["--no-rc"])[1]
    assert off.rc == "" and "--remote-control" not in claude_cmd(off, "/approve")
    assert parse(["--rc=foo"])[1].rc == "foo"
    monkeypatch.setenv("RC", "0")
    assert parse([])[1].rc == ""
    monkeypatch.setenv("RC", "bar")
    assert parse([])[1].rc == "bar"


def test_help_has_no_stale_lines(capsys):
    assert main(["-h"]) == 0
    o = capsys.readouterr().out
    assert "not ported yet" not in o and "--no-rc" in o


def test_banner_only_on_tty(capsys):
    import io

    from vipr.pilot.banner import banner, show

    show(io.StringIO())  # not a tty: silent
    assert capsys.readouterr().out == ""
    assert "◆" in banner(color=False) and "\x1b[" not in banner(color=False)


def test_banner_subcommand_is_session_start_hook_json(repo, capsys):
    from vipr.pilot import cli

    assert cli.main(["banner", str(repo)]) == 0
    msg = json.loads(capsys.readouterr().out)["systemMessage"]
    assert "◆" in msg and "\x1b[" not in msg
