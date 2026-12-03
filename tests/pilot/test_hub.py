# ruff: noqa: E501
"""vipr pilot hub/chat: claude argv parity with autopilot.sh:301-304, events.log reset, children reaped."""

import json
import os
import subprocess

from tests.pilot.test_claude import STREAM
from tests.pilot.test_cli import repo  # noqa: F401
from vipr.pilot import hub as hubmod
from vipr.pilot.cli import main
from vipr.pilot.loop import SKILL_DIR
from vipr.pilot.ports import ClaudeHubFrontend


def fake_claude(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "stream.jsonl").write_text(STREAM)
    rec = tmp_path / "argv.json"
    fake = bindir / "claude"
    fake.write_text(
        f"#!{os.sys.executable}\nimport sys, json, os\n"
        f"if '-p' in sys.argv:\n    sys.stdout.write(open('{tmp_path}/stream.jsonl').read()); sys.exit(0)\n"
        f"json.dump({{'argv': sys.argv[1:], 'cwd': os.getcwd(), 'compact': os.environ.get('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE'), 'events': open('.autopilot/events.log').read()}}, open('{rec}', 'w'))\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    return rec


def test_hub_passes_rules_settings_and_resets_events(repo, tmp_path, monkeypatch):  # noqa: F811
    rec = fake_claude(tmp_path, monkeypatch)
    (repo / ".autopilot/events.log").write_text("stale\n")
    pids = []

    def popen(*a, **k):
        p = subprocess.Popen(*a, **k)
        pids.append(p)
        return p

    monkeypatch.setattr(hubmod.time, "sleep", lambda n: None)
    assert hubmod.hub(__import__("vipr.pilot.loop", fromlist=["Config"]).Config(root=repo, rc="1", cont=True), [str(repo)], popen=popen, wait_url=1) == 0
    got = json.loads(rec.read_text())
    assert got["argv"][:3] == ["--remote-control", f"autopilot-{repo.name}", "--continue"]
    assert got["argv"][3:5] == ["--model", "sonnet"]
    assert got["argv"][5] == "--settings"
    assert json.loads(got["argv"][6]) == {"statusLine": {"type": "command", "command": "vipr pilot hubline", "refreshInterval": 2}}
    assert got["argv"][7:9] == ["--append-system-prompt", hubmod.HUB_RULES]
    assert got["argv"][9].startswith("Load the Monitor tool") and got["argv"][9].endswith("todo.md).")
    assert got["compact"] == "30"
    assert "stale" not in got["events"]
    assert len(pids) == 2 and all(p.poll() is not None for p in pids)  # loop child + ui gone
    assert json.loads((repo / ".autopilot/slots.json").read_text()) == []
    assert not (repo / ".autopilot/loop.pid").exists()


def test_main_chat_opens_session(repo, monkeypatch, capsys):  # noqa: F811
    from vipr.pilot import cli

    seen = []
    monkeypatch.setattr(cli, "_session", lambda cfg, prompt=None: seen.append((cfg.root, prompt)))
    assert main(["chat", str(repo)]) == 0
    assert seen == [(repo, None)] and "/todo <request>" in capsys.readouterr().out


def test_claude_hub_frontend_writes_event(tmp_path):
    (tmp_path / ".autopilot").mkdir()
    pk = tmp_path / "g1.md"
    pk.write_text("---\nkind: design\n---\n")
    f = ClaudeHubFrontend(tmp_path)
    f.ask(pk)
    f.notify("hello")
    lines = (tmp_path / ".autopilot/events.log").read_text().splitlines()
    assert "gates waiting (1): g1.md:kind: design" in lines[0] and lines[1].endswith(" hello")


def test_hub_rules_ask_user_on_failed_step():
    assert "Retry as is" in hubmod.HUB_RULES and "answered" in hubmod.HUB_RULES
    assert "re-plan" not in hubmod.HUB_RULES
    skill = (SKILL_DIR / "SKILL.md").read_text() if (SKILL_DIR / "SKILL.md").exists() else ""
    assert "re-plans it via" not in skill


def test_hub_rules_notify_before_asking():
    assert "PushNotification" in hubmod.HUB_RULES


def test_hub_rules_write_permission_packet_and_never_ask_to_run_command():
    r = hubmod.HUB_RULES
    assert "idle: permission denied: <cmd>" in r and "write .autopilot/gates/<id>.md if absent" in r
    assert "kind: permission" in r and "Bash(<cmd> *)" in r and "retry: yes" in r and "approve-token" in r
    assert "never reply with text that asks the user to run a command" in r
    assert "still ask with AskUserQuestion" in r


def _hub_with_dead_loop(repo, tmp_path, monkeypatch, stop, argv=None, code=0):  # noqa: F811
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "claude"
    fake.write_text(f"#!{os.sys.executable}\nimport time\ntime.sleep(0.6)\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setattr(hubmod, "LOOP_POLL", 0.05)

    def popen(cmd, **k):
        if "loop" in cmd:  # loop child exits at once; STOP is written after hub() clears it
            if stop:
                (repo / ".autopilot/STOP").write_text("")
            return subprocess.Popen([os.sys.executable, "-c", f"raise SystemExit({code})"])
        return subprocess.Popen(cmd, **k)

    cfg = __import__("vipr.pilot.loop", fromlist=["Config"]).Config(root=repo)
    assert hubmod.hub(cfg, argv or [str(repo)], popen=popen, wait_url=1) == 0
    return (repo / ".autopilot/events.log").read_text()


def test_hub_reports_loop_that_exited(repo, tmp_path, monkeypatch):  # noqa: F811
    assert "loop dead: pid" in _hub_with_dead_loop(repo, tmp_path, monkeypatch, stop=False)


def test_hub_silent_on_planned_once_exit(repo, tmp_path, monkeypatch):  # noqa: F811
    assert "loop dead:" not in _hub_with_dead_loop(repo, tmp_path, monkeypatch, stop=False, argv=["--once", str(repo)])


def test_hub_reports_once_loop_that_failed(repo, tmp_path, monkeypatch):  # noqa: F811
    assert "loop dead: pid" in _hub_with_dead_loop(repo, tmp_path, monkeypatch, stop=False, argv=["--once", str(repo)], code=1)


def test_hub_silent_on_loop_exit_when_stopped(repo, tmp_path, monkeypatch):  # noqa: F811
    assert "loop dead:" not in _hub_with_dead_loop(repo, tmp_path, monkeypatch, stop=True)


def test_hub_rules_report_dead_loop_without_restarting():
    assert "loop dead:" in hubmod.HUB_RULES and "not restart" in hubmod.HUB_RULES
