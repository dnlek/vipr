# ruff: noqa: E501
"""why_idle / reask / starved (autopilot.sh:76-125, 256-270), rebuilt from test/whyidle.test.sh and test/starved.test.sh."""

import datetime
import os
import re
import subprocess

import pytest

from vipr.pilot.loop import Config, LoopMemory, _starved, pass_once, reask, why_idle
from vipr.pilot.ports import TickResult

Y = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()  # noqa: DTZ011
T = datetime.date.today().isoformat()  # noqa: DTZ011


class Events:
    def __init__(self):
        self.lines = []

    def event(self, line):
        self.lines.append(line)


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".autopilot" / "gates").mkdir(parents=True)
    return tmp_path


def idle(root, mem, ev, rawtxt, out, pk):
    raw = root / "raw"
    raw.write_text(rawtxt)
    why_idle(mem, root, ev, raw, out, pk)


def gate(root, name):
    p = root / ".autopilot" / "gates" / name
    return p.read_text() if p.exists() else None


def whyidle_text(root):
    return (root / ".autopilot" / "why-idle").read_text()


def test_denied_cmd_text_and_dedupe(root):
    mem, ev = LoopMemory(), Events()
    for _ in range(2):
        idle(root, mem, ev, '{"type":"user","content":"Permission denied: pytest tests/"}\n', "AUTOPILOT: IDLE", "")
    assert "permission denied: pytest → add Bash(pytest *) to .claude/settings.json" in whyidle_text(root)
    assert len([e for e in ev.lines if e.startswith("idle:")]) == 1


def _stale(root):
    p = root / ".autopilot" / "gates" / "14-c.md"
    p.write_text(f"---\nkind: permission\nstep: #14 c\nask: Step #14 c was denied `pytest`: allow it?\nevidence: denied `pytest`\napprove-token: approved {Y}\n---\n")
    return p


def test_new_denial_replaces_stale_permission_packet(root):
    _stale(root)
    idle(root, LoopMemory(), Events(), "Permission denied: grep foo\n", "AUTOPILOT: IDLE", "#14 c")
    g = gate(root, "14-c.md")
    assert "denied `grep`" in g
    assert "`pytest`" not in g


def test_same_command_keeps_packet_and_allowed_text(root):
    p = _stale(root)
    before = p.read_text()
    idle(root, LoopMemory(), Events(), "Permission denied: pytest\n", "AUTOPILOT: IDLE", "#14 c")
    assert p.read_text() == before
    (root / ".claude").mkdir()
    (root / ".claude" / "settings.json").write_text('{"permissions":{"allow":["Bash(grep *)"]}}')
    ev = Events()
    idle(root, LoopMemory(), ev, "Permission denied: grep foo\n", "AUTOPILOT: IDLE", "#14 c")
    assert "add Bash(grep" not in whyidle_text(root)
    assert "permission denied: grep (step 14 c, not covered by allow rules)" in whyidle_text(root)


def test_nothing_runnable_and_blocked(root):
    mem, ev = LoopMemory(), Events()
    idle(root, mem, ev, "", "AUTOPILOT: IDLE", "none")
    (root / ".autopilot" / "gates" / "x.md").touch()
    mem.lastwhy = ""
    idle(root, mem, ev, "", "AUTOPILOT: IDLE", "none")
    assert "nothing runnable: 1 gated, 0 waiting" in whyidle_text(root)
    idle(root, mem, ev, "", "Blocked: needs API key", "1.a")
    assert "blocked: needs API key" in whyidle_text(root)
    assert len(ev.lines) == 3


def test_wide_denial_packet(root):
    idle(root, LoopMemory(), Events(), "· `spike` and `node scripts/spike.mjs` denied (approval required)\n", "AUTOPILOT: IDLE", "#11 g")
    g = gate(root, "11-g.md")
    assert "kind: permission" in g
    assert "node scripts/spike.mjs" in g
    assert "evidence: denied `" in g


def test_stuck_after_two_picks_one_event(root):
    mem, ev = LoopMemory(), Events()
    idle(root, mem, ev, "", "AUTOPILOT: IDLE", "#12 a")
    assert gate(root, "12-a.md") is None
    idle(root, mem, ev, "", "AUTOPILOT: IDLE", "#12 a")
    idle(root, mem, ev, "", "AUTOPILOT: IDLE", "#12 a")
    assert "kind: needs user" in gate(root, "12-a.md")
    assert len([e for e in ev.lines if re.match(r"idle: .*stuck", e)]) == 1


def test_progress_no_packet(root):
    mem, ev = LoopMemory(), Events()
    idle(root, mem, ev, "", "AUTOPILOT: WORKED", "#13 a")
    idle(root, mem, ev, "", "AUTOPILOT: WORKED", "#14 a")
    assert list((root / ".autopilot" / "gates").iterdir()) == []


def test_prose_denial_and_done_step(root):
    mem, ev = LoopMemory(), Events()
    idle(root, mem, ev, "denied: starved\n", "AUTOPILOT: WORKED", "#6 a")
    assert list((root / ".autopilot" / "gates").iterdir()) == []
    assert ev.lines == []
    idle(root, mem, ev, "denied: pytest\n", "AUTOPILOT: WORKED", "#6 a")
    assert gate(root, "6-a.md")
    (root / ".autopilot" / "gates" / "6-a.md").unlink()
    mem.lastwhy = ""
    (root / "todo.md").write_text("- [x] **#6 a** done\n")
    idle(root, mem, ev, "denied: pytest\n", "AUTOPILOT: WORKED", "#6 a")
    assert gate(root, "6-a.md") is None


def test_blocked_ask(root):
    idle(root, LoopMemory(), Events(), "approval required\n", "AUTOPILOT: IDLE\nBlocked: needs the staging API key from ops", "#8 b")
    g = gate(root, "8-b.md")
    assert "ask: Step #8 b was blocked: needs the staging API key from ops: rewrite or skip?" in g
    assert "denied `step" not in g
    assert "evidence: blocked while running step #8 b" in g


@pytest.mark.parametrize(
    ("rawtxt", "kind", "has", "hasnt"),
    [
        ("Bash has been denied", "needs user", None, "been"),
        ("permission denied for `cooking-converter/turkey-size-calculator`", "needs user", None, "turkey-size"),
        ("executor was denied `node scripts/pull-page.mjs`", "permission", "node scripts/pull-page.mjs", "Bash(cooking"),
    ],
)
def test_command_like_tokens_only(root, rawtxt, kind, has, hasnt):
    idle(root, LoopMemory(), Events(), rawtxt + "\n", "AUTOPILOT: IDLE", "#9 e")
    g = gate(root, "9-e.md")
    assert f"kind: {kind}" in g
    assert has is None or has in g
    assert hasnt.lower() not in g.lower()


def test_reask_clears_and_rate_limits(root):
    mem = LoopMemory(laststarved="x", lastg="y")
    reask(mem, root, 0)
    assert mem.laststarved == "x"  # n=0: untouched
    reask(mem, root, 1)
    assert (mem.laststarved, mem.lastg) == ("", "")
    assert (root / ".autopilot" / "reask.ts").exists()
    mem.laststarved = "x"
    reask(mem, root, 1)  # within REASK_SEC
    assert mem.laststarved == "x"
    os.utime(root / ".autopilot" / "reask.ts", (1, 1))
    (root / ".autopilot" / "asking").touch()  # a pending hub question also blocks
    reask(mem, root, 1)
    assert mem.laststarved == "x"


# -- starved: state fed to the real starved.sh ----------------------------------------------------

def _state(*ids):
    return {"slots": 3, "running": [], "queue": [], "usage": {}, "blocked": [{"id": f"#{i}", "name": f"n{i}", "why": "gated"} for i in ids]}


def starved(root, mem, ev, *ids):
    _starved(Config(root=root, hub=True), mem, ev, _state(*ids))


def test_starved_events_and_filters(root):
    a = root / ".autopilot"
    st = {"slots": 3, "running": [], "queue": [], "usage": {}, "blocked": [{"id": "#1 a", "name": "alpha", "why": "gated"}, {"id": "#2 b", "name": "beta", "why": "needs user"}]}
    ev = Events()
    _starved(Config(root=root, hub=True), LoopMemory(), ev, st)  # (a) no gates.later file: must not swallow output
    assert ev.lines == ["starved (2): #1 a alpha [approve]; #2 b beta [unblock]"]
    ev = Events()
    (a / "gates.later").write_text("#1 a\n")
    (a / "starved.seen").unlink()
    _starved(Config(root=root, hub=True), LoopMemory(), ev, st)  # (b) gates.later filters
    assert ev.lines == ["starved (1): #2 b beta [unblock]"]


def test_starved_dedupe_and_new_ids(root):
    ev, mem = Events(), LoopMemory()
    starved(root, mem, ev, 1, 2)
    starved(root, mem, ev, 1, 2)  # (c) same set twice
    assert len(ev.lines) == 1
    starved(root, mem, ev, 2, 1)  # (d) reorder is not new
    starved(root, mem, ev, 1, 2, 3)
    assert len(ev.lines) == 2


@pytest.mark.parametrize(("later", "n"), [(f"#1 a {Y}", 2), (f"#1 a {T}", 1), ("#1 a", 1)])
def test_starved_later_expiry(root, later, n):
    (root / ".autopilot" / "gates.later").write_text(later + "\n")
    ev = Events()
    st = {"slots": 3, "running": [], "queue": [], "usage": {}, "blocked": [{"id": "#1 a", "name": "alpha", "why": "gated"}, {"id": "#2 b", "name": "beta", "why": "needs user"}]}
    _starved(Config(root=root, hub=True), LoopMemory(), ev, st)
    assert ev.lines[0].startswith(f"starved ({n})")


def test_starved_reask_reemits_after_window(root):
    ev, mem = Events(), LoopMemory(lastg="x")
    starved(root, mem, ev, 1, 2)
    (root / ".autopilot" / "reask.ts").touch()
    reask(mem, root, 1)  # within REASK_SEC: no reset
    starved(root, mem, ev, 1, 2)
    assert len(ev.lines) == 1
    os.utime(root / ".autopilot" / "reask.ts", (1, 1))
    reask(mem, root, 1)  # window passed: laststarved cleared
    starved(root, mem, ev, 1, 2)
    assert len(ev.lines) == 2


# -- pass_once wiring ------------------------------------------------------------------------------

class Fake:
    def __init__(self, root, out):
        self.root, self.out = root, out

    def run(self, prompt, *, budget, on_event, extra_tools=()):
        return TickResult(self.out, 0, None, self.root / ".autopilot" / "last-tick.jsonl")


@pytest.fixture
def repo(root):
    (root / "todo.md").write_text("## Plan\n1. [ ] **#1 — x** (M)\n   a. [ ] **A** (S; sonnet). Files: `src/a.sh`.\n")
    for c in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
        subprocess.run(["git", *c], cwd=root, check=True)
    return root


def test_pass_once_stop_without_stop_file_dedupes(repo):
    mem, ev = LoopMemory(), Events()
    cfg = Config(root=repo, branch="current")
    for _ in range(2):
        assert pass_once(cfg, Fake(repo, "AUTOPILOT: STOP"), ev, mem) == "IDLE"
    assert len([e for e in ev.lines if e.startswith("idle: tick said STOP")]) == 1
    assert mem.laststop is True


def test_pass_once_worked_resets_memory(repo):
    mem = LoopMemory(lastpk="1.a", pkn=3, laststop=True)
    assert pass_once(Config(root=repo), Fake(repo, "AUTOPILOT: WORKED"), Events(), mem) == "WORKED"
    assert (mem.lastpk, mem.pkn, mem.laststop) == ("", 0, False)


def test_pass_once_idle_runs_why_idle(repo):
    mem = LoopMemory()
    pass_once(Config(root=repo), Fake(repo, "AUTOPILOT: IDLE"), Events(), mem)
    assert mem.lastpk != "" or mem.lastwhy.startswith("nothing runnable")


def _tick_raw(*cmds):
    import json

    den = [{"tool_name": "Bash", "tool_input": {"command": c}} for c in cmds]
    return json.dumps({"type": "system"}) + "\n" + json.dumps({"type": "result", "result": "need Bash approval", "permission_denials": den}) + "\n"


LOGCMD = 'echo "$(date -Iseconds) tick ..." >> .autopilot/log.md && tail -3 .autopilot/log.md'
CHMOD = "chmod +x hello.sh && ./hello.sh | grep -qx hello && echo TEST_PASS"


def test_denials_json_gate_rules_from_commands(root):
    mem, ev = LoopMemory(), Events()
    idle(root, mem, ev, _tick_raw(CHMOD, LOGCMD), "need Bash approval", "#1 a")
    g = gate(root, "1-a.md")
    assert "Bash(./hello.sh *)" in g
    assert "Bash(chmod *)" not in g and "Bash(echo *)" not in g  # in allow.base: dropped
    assert "`hello" not in g and "Bash(hello" not in g
    assert "Bash(./hello.sh *)" in whyidle_text(root)


def test_denials_json_allowed_subcommands_dropped(root):
    (root / ".claude").mkdir()
    (root / ".claude" / "settings.json").write_text('{"permissions":{"allow":["Bash(./hello.sh *)","Bash(uv run *)"]}}')
    idle(root, LoopMemory(), Events(), _tick_raw("chmod +x a && ./hello.sh x && uv run foo"), "x", "#1 a")
    g = gate(root, "1-a.md")
    assert "Bash(chmod *)" in g and "Bash(./hello.sh *)" not in g and "Bash(uv *)" not in g


def test_denials_only_own_bookkeeping_no_packet_pk_none(root):
    ev = Events()
    idle(root, LoopMemory(), ev, _tick_raw(LOGCMD), "need Bash approval", "none")
    assert gate(root, "none.md") is None and not list((root / ".autopilot" / "gates").glob("*"))
    assert "step none" not in whyidle_text(root)
    assert sum("tick denied own command" in ln for ln in ev.lines) == 1


def test_empty_denials_skip_prose_fallback(root):
    # smoke2 2026-12-04: permission_denials [] but the text mentioned a denied `head` -> false permission reason
    idle(root, LoopMemory(), Events(), _tick_raw(), "earlier: permission denied: `head -c 600 x` (needs approval)", "none")
    assert "head" not in whyidle_text(root)


def test_starved_reraised_after_reask_sec_when_unchanged(root):
    mem, ev = LoopMemory(), Events()
    starved(root, mem, ev, "1 a")
    starved(root, mem, ev, "1 a")
    assert len(ev.lines) == 1  # unchanged, within REASK_SEC
    os.utime(root / ".autopilot" / "starved.ts", (1, 1))
    starved(root, mem, ev, "1 a")
    assert len(ev.lines) == 2


def test_idle_no_packets_names_blocked_step(root):
    (root / "todo.md").write_text("## #2 T\n   a. [ ] **A** (S; sonnet; needs approval): go\n   b. [ ] **B** (S; sonnet; needs a): go\n")
    mem, ev = LoopMemory(), Events()
    idle(root, mem, ev, "", "AUTOPILOT: IDLE", "none")
    assert "nothing runnable: #2 a gated" in whyidle_text(root)
