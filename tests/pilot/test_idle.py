# ruff: noqa: E501
"""why_idle / reask / starved (autopilot.sh:76-125, 256-270), rebuilt from test/whyidle.test.sh and test/starved.test.sh."""

import datetime
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from vipr.pilot import loop
from vipr.pilot.loop import Config, LoopMemory, _starved, pass_once, reask, why_idle
from vipr.pilot.ports import TickResult

AP = Path(loop.SKILL_DIR / "autopilot.sh")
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


# -- parity: the real bash why_idle on the same fixtures ------------------------------------------

SEQS = [
    [("Permission denied: pytest tests/\n", "AUTOPILOT: IDLE", "#1 a")] * 2,
    [("· `spike` and `node scripts/spike.mjs` denied (approval required)\n", "AUTOPILOT: IDLE", "#11 g")],
    [("", "AUTOPILOT: IDLE", "#12 a")] * 3,
    [("approval required\n", "AUTOPILOT: IDLE\nBlocked: needs the staging API key from ops", "#8 b")],
    [("Bash has been denied\n", "AUTOPILOT: IDLE", "#9 e")],
    [("", "AUTOPILOT: IDLE", "none")],
    [("", "Blocked: needs API key", "#1 a")],
    [("denied: starved\n", "AUTOPILOT: WORKED", "#6 a"), ("denied: pytest\n", "AUTOPILOT: WORKED", "#6 a")],
]


def _snapshot(d):
    a = d / ".autopilot"
    gates = {p.name: p.read_text() for p in sorted((a / "gates").glob("*.md"))}
    why = re.sub(r"^\d\d:\d\d ", "", (a / "why-idle").read_text()) if (a / "why-idle").exists() else None
    return gates, why


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("seq", SEQS)
def test_parity_with_bash_why_idle(tmp_path, seq):
    bd, pd = tmp_path / "bash", tmp_path / "py"
    for d in (bd, pd):
        (d / ".autopilot" / "gates").mkdir(parents=True)
    script = 'eval "$(sed -n \'/^ev() {/p;/^why_idle() {/,/^}/p;/^reask() {/,/^}/p\' "$AP")"\nHUB=1; unset pk lastpk pkn\n'
    for i, (rawt, out, pk) in enumerate(seq):
        (bd / f"raw{i}").write_text(rawt)
        script += f'pk={json.dumps(pk)}; why_idle raw{i} {json.dumps(out)} "$pk"\n'
    subprocess.run(["bash", "-c", script], cwd=bd, env={**os.environ, "AP": str(AP), "AP_DIR": str(AP.parent)}, check=True, capture_output=True)
    mem, ev = LoopMemory(), Events()
    for rawt, out, pk in seq:
        idle(pd, mem, ev, rawt, out, pk)
    bev = [re.sub(r"^\d\d:\d\d ", "", ln) for ln in (bd / ".autopilot" / "events.log").read_text().splitlines()] if (bd / ".autopilot" / "events.log").exists() else []
    assert _snapshot(pd) == _snapshot(bd)
    assert ev.lines == bev
