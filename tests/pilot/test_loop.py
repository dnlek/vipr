# ruff: noqa: E501
"""pass_once on a tmp fixture repo with a fake harness (no real claude, no real git state)."""

import json
import subprocess
import time
from pathlib import Path

import pytest

from vipr.pilot import loop
from vipr.pilot.loop import Config, pass_once
from vipr.pilot.ports import TickResult

TODO = """# todo
## Plan
1. [ ] **#1 — x** (M)
   a. [ ] **A** (S; sonnet). Files: `src/a.sh`.
"""


class Fake:
    def __init__(self, root: Path, out: str = "AUTOPILOT: WORKED", during=None):
        self.root, self.out, self.prompts, self.extra, self.during = root, out, [], [], during

    def run(self, prompt, *, budget, on_event, extra_tools=()):
        self.prompts.append(prompt)
        self.extra.append(list(extra_tools))
        if self.during:
            self.during()
        (self.root / ".autopilot" / "slots.json").write_text('[{"id":"x"}]\n')  # a tick leaves slots behind
        return TickResult(self.out, 0, None, self.root / ".autopilot" / "last-tick.jsonl")


class Events:
    def __init__(self):
        self.lines = []

    def event(self, line):
        self.lines.append(line)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "todo.md").write_text(TODO)
    (tmp_path / ".autopilot").mkdir()
    for c in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
        subprocess.run(["git", *c], cwd=tmp_path, check=True)
    return tmp_path


def test_stop_file_no_harness(repo):
    (repo / ".autopilot" / "STOP").write_text("")
    h = Fake(repo)
    assert pass_once(Config(root=repo), h, Events()) == "STOP"
    assert h.prompts == []


def test_over_cap_pauses(repo):
    usage = {"five_hour": {"utilization": 0.9, "resetsAt": int(time.time()) + 3600}}
    (repo / ".autopilot" / "usage.json").write_text(json.dumps(usage))
    h, ev = Fake(repo), Events()
    assert pass_once(Config(root=repo), h, ev) == "IDLE"
    assert h.prompts == []
    assert any(line.startswith("paused:") for line in ev.lines)


def test_runnable_step_ticks_and_clears_slots(repo):
    h = Fake(repo)
    assert pass_once(Config(root=repo), h, Events()) == "WORKED"
    assert h.prompts == ["/pilot picked: #1 a"]
    assert json.loads((repo / ".autopilot" / "slots.json").read_text()) == []
    assert not (repo / ".autopilot" / "picked.json").exists()
    assert (repo / ".autopilot" / "branch").read_text().strip() == "main"


def test_force_runs_past_cap_and_is_consumed(repo):
    usage = {"five_hour": {"utilization": 0.9, "resetsAt": int(time.time()) + 3600}}
    (repo / ".autopilot" / "usage.json").write_text(json.dumps(usage))
    (repo / ".autopilot" / "FORCE").write_text("")
    h, ev = Fake(repo, "AUTOPILOT: IDLE"), Events()
    assert pass_once(Config(root=repo), h, ev) == "IDLE"
    assert len(h.prompts) == 1 and not (repo / ".autopilot" / "FORCE").exists()
    assert any(line.startswith("force:") for line in ev.lines)


def test_stop_line_without_real_stop_is_blocked_idle(repo):
    ev = Events()
    assert pass_once(Config(root=repo), Fake(repo, "AUTOPILOT: STOP"), ev) == "IDLE"
    assert "STOP: autopilot stopped" not in ev.lines


def test_stop_line_with_stop_file_or_foreign_branch_is_real(repo):
    ev = Events()
    h = Fake(repo, "AUTOPILOT: STOP", during=lambda: (repo / ".autopilot" / "STOP").write_text(""))
    assert pass_once(Config(root=repo), h, ev) == "STOP"
    assert "STOP: autopilot stopped" in ev.lines
    (repo / ".autopilot" / "STOP").unlink()
    ev = Events()
    sw = lambda: subprocess.run(["git", "switch", "-q", "-c", "other"], cwd=repo, check=True)  # noqa: E731
    assert pass_once(Config(root=repo), Fake(repo, "AUTOPILOT: STOP", during=sw), ev) == "STOP"
    assert "STOP: autopilot stopped" in ev.lines


def _stubs(tmp_path, monkeypatch, **scripts):
    d = tmp_path / "skill"
    d.mkdir()
    for n, body in scripts.items():
        (d / n).write_text(body)
    monkeypatch.setattr(loop, "SKILL_DIR", d)


def test_sense_lane_passes_playwright_tools(repo, tmp_path, monkeypatch):
    _stubs(tmp_path, monkeypatch)
    monkeypatch.setattr(loop, "sense", lambda root, skill, name: "llm")
    (repo / ".autopilot" / "sensors").mkdir()
    (repo / ".autopilot" / "sensors" / "s1.sh").write_text("")
    (repo / ".autopilot" / "config.json").write_text('{"sensors":{"s1":"daily"}}')
    h = Fake(repo)
    pass_once(Config(root=repo), h, Events())
    assert h.prompts[0] == "/pilot sense s1" and h.extra[0] == loop.PW
    assert h.extra[1] == []


def test_hub_runs_ready_after_tick(repo, tmp_path, monkeypatch):
    _stubs(tmp_path, monkeypatch)
    monkeypatch.setattr(loop, "ready", lambda root: ["ready: #1"])
    ev = Events()
    pass_once(Config(root=repo, hub=True), Fake(repo), ev)
    assert ev.lines.count("ready: #1") == 2  # before and after the tick


def test_queued_merge_runs_before_tick(repo, tmp_path, monkeypatch):
    _stubs(tmp_path, monkeypatch)
    (repo / ".autopilot" / "commands").mkdir()
    q = repo / ".autopilot" / "commands" / "merge.md"
    q.write_text("")
    h, ev = Fake(repo), Events()
    pass_once(Config(root=repo), h, ev)
    assert h.prompts == ["/merge exec", "/pilot picked: #1 a"]
    assert h.extra[0] == ["Bash(gh *)"] and not q.exists()
    assert "release: merge finished (see log.md)" in ev.lines


def test_tidy_event_only_when_changes(repo, tmp_path, monkeypatch):
    _stubs(tmp_path, monkeypatch)
    monkeypatch.setattr(loop, "tidy", lambda root: "3 changes")
    ev = Events()
    pass_once(Config(root=repo), Fake(repo), ev)
    assert "tidy: 3 changes" in ev.lines
    monkeypatch.setattr(loop, "tidy", lambda root: "0 changes")
    ev = Events()
    pass_once(Config(root=repo), Fake(repo), ev)
    assert not any(line.startswith("tidy:") for line in ev.lines)


def test_gitscan_deduped(repo, tmp_path, monkeypatch):
    _stubs(tmp_path, monkeypatch)
    monkeypatch.setattr(loop, "gitscan", lambda root: "git: 2 stale")
    ev = Events()
    for _ in range(2):
        pass_once(Config(root=repo), Fake(repo), ev)
    assert ev.lines.count("git: 2 stale") == 1


def test_broken_sensor_does_not_stop_tick(repo, tmp_path, monkeypatch):
    _stubs(tmp_path, monkeypatch)

    def boom(root, skill, name):
        raise loop.SenseError("no sensor s1")

    monkeypatch.setattr(loop, "sense", boom)
    (repo / ".autopilot" / "sensors").mkdir()
    (repo / ".autopilot" / "sensors" / "s1.sh").write_text("")
    (repo / ".autopilot" / "config.json").write_text('{"sensors":{"s1":"daily"}}')
    h = Fake(repo)
    assert pass_once(Config(root=repo), h, Events()) == "WORKED"
    assert h.prompts == ["/pilot picked: #1 a"]


def test_tick_that_finishes_its_step_without_sentinel_is_worked(repo):
    # trainzit 2026-12-04: tick ended `- → next: b …` with #8 a done; loop read IDLE and slept 15 min
    def finish():
        (repo / "todo.md").write_text(TODO.replace("a. [ ]", "a. [x]"))

    h = Fake(repo, out="- → next: b Several trains", during=finish)
    assert pass_once(Config(root=repo), h, Events()) == "WORKED"
    assert pass_once(Config(root=repo), Fake(repo, out="- → next: nothing"), Events()) == "IDLE"  # nothing picked → still idle
