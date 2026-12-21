import json
import subprocess
import time

import pytest

from vipr.pilot.claude import SKILL_DIR, ClaudeHarness
from vipr.pilot.ports import EventsLog


def start(i, typ, desc):
    c = [
        {
            "type": "tool_use",
            "id": i,
            "name": "Agent",
            "input": {"subagent_type": typ, "description": desc},
        }
    ]
    return json.dumps({"type": "assistant", "message": {"content": c}})


def finish(i, err=False):
    c = [{"type": "tool_result", "tool_use_id": i, "content": "done", "is_error": err}]
    return json.dumps({"type": "user", "message": {"content": c}})


RL = {
    "five_hour": {"utilization": 0.42, "resetsAt": 4102444800},
    "seven_day": {"utilization": 0.1, "resetsAt": 4102444800},
}
STREAM = "\n".join([
    start("t1", "coder", "add a"),
    start("t2", "reviewer", "check  b"),
    start("t3", "coder", "x" * 100),
    "not json at all",
    json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": RL}}),
    finish("t2", err=True),
    finish("zzz"),
    json.dumps({"type": "result", "result": "did stuff\nAUTOPILOT: WORKED #1",
                "total_cost_usd": 0.07}),
]) + "\n"  # fmt: skip


@pytest.fixture
def env(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "stream.jsonl").write_text(STREAM)
    fake = bindir / "claude"
    fake.write_text(
        "#!/bin/sh\n"
        f'for a in "$@"; do printf \'%s\\n\' "$a"; done > {tmp_path}/argv\n'
        f"cat {tmp_path}/stream.jsonl\nexit 3\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    root = tmp_path / "proj"
    (root / ".autopilot").mkdir(parents=True)
    (root / ".autopilot" / "allow.txt").write_text("Bash(make *)\n\nBash(just *)\n")
    return tmp_path, root


def jq(args, inp):
    return subprocess.run(
        ["jq", *args], input=inp, capture_output=True, text=True, check=True
    ).stdout


def test_tick(env):
    tmp, root = env
    got = []
    res = ClaudeHarness("haiku", root).run("/pilot picked: 1", budget=1.5, on_event=got.append)

    base = (SKILL_DIR / "allow.base").read_text().split("\n")
    tools = " ".join([x for x in base if x] + ["Bash(make *)", "Bash(just *)"])
    assert (tmp / "argv").read_text().splitlines() == [
        "-p", "/pilot picked: 1", "--model", "haiku", "--max-budget-usd", "1.5",
        "--permission-mode", "acceptEdits", "--allowedTools", tools,
        "--output-format", "stream-json", "--verbose",
    ]  # fmt: skip

    assert got == [
        "▶ coder: add a",
        "▶ reviewer: check b",
        "▶ coder: " + "x" * 80,
        "✗ reviewer: check b",
    ]

    have = json.loads((root / ".autopilot/slots.json").read_text())
    assert [x["id"] for x in have] == ["t1", "t3"]
    assert [x["desc"] for x in have] == ["coder: add a", "coder: " + "x" * 80]
    assert abs(have[0]["since"] - time.time()) < 60

    usage = jq(
        [
            "-c",
            "-R",
            'fromjson? | select(.type=="rate_limit_event") | .rate_limit_info.unifiedWindows',
        ],
        STREAM,
    )
    assert (root / ".autopilot/usage.json").read_text() == usage.splitlines()[-1] + "\n"

    assert (res.out, res.rc, res.cost) == ("did stuff\nAUTOPILOT: WORKED #1", 3, 0.07)
    assert res.raw.read_text() == STREAM
    led = json.loads((root / ".autopilot/cost.jsonl").read_text().splitlines()[-1])
    assert (led["five_hour"], led["seven_day"], led["what"]) == (42.0, 10.0, "AUTOPILOT: WORKED #1")
    assert (led["d5"], led["d7"]) == (42.0, 10.0)


def test_events_log(tmp_path):
    EventsLog(tmp_path).event("hello")
    EventsLog(tmp_path, enabled=False).event("no")
    ln = (tmp_path / ".autopilot/events.log").read_text().splitlines()
    assert len(ln) == 1 and ln[0][2] == ":" and ln[0][6:] == "hello"


def test_extra_tools_appended_after_allow_txt(env):
    _, root = env
    argv = ClaudeHarness("haiku", root).argv("p", 1.5, ["mcp__x", "mcp__y"])
    allowed = argv[argv.index("--allowedTools") + 1]
    assert allowed.endswith("Bash(just *) mcp__x mcp__y")


def test_base_allows_tick_bookkeeping_tools(tmp_path):
    tools = ClaudeHarness("haiku", tmp_path).tools()
    assert "Bash(chmod *)" in tools
    assert "Bash(echo *)" in tools


def test_tick_that_lingers_after_its_result_is_ended(env, monkeypatch):
    """claude -p can stay alive after its final result (MCP child); the tick must still end."""
    tmp, root = env
    monkeypatch.setattr("vipr.pilot.claude._LINGER", 0.5)
    def tasks(t):
        return json.dumps({"type": "system", "subtype": "background_tasks_changed", "tasks": t})

    bg, done = tasks([{"task_id": "a"}]), tasks([])
    r1 = json.dumps({"type": "result", "result": "agent running"})
    r2 = json.dumps({"type": "result", "result": "AUTOPILOT: WORKED #1"})
    (tmp / "stream.jsonl").write_text(f"{bg}\n{r1}\n")
    (tmp / "bin" / "claude").write_text(
        f"#!/bin/sh\ncat {tmp}/stream.jsonl\nsleep 1\necho '{done}'\necho '{r2}'\nexec sleep 30\n"
    )
    t0 = time.time()
    res = ClaudeHarness("haiku", root).run("/pilot picked: 1", budget=1, on_event=lambda _: None)
    assert time.time() - t0 < 10
    assert res.out == "agent running\nAUTOPILOT: WORKED #1"  # no kill while the agent ran
    assert res.rc == 0


def test_usage_written_when_event_arrives_not_at_tick_end(env):
    """captured 2026-12-03 reading; a tick that dies mid-run must still leave it behind."""
    tmp, root = env
    w = {
        "five_hour": {"utilization": 0.86, "resetsAt": 1796263800, "status": "allowed"},
        "seven_day": {"utilization": 0.44, "resetsAt": 1796634000, "status": "allowed"},
    }
    ev = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": w}})
    (tmp / "stream.jsonl").write_text(ev + "\n")
    (tmp / "bin" / "claude").write_text(
        f"#!/bin/sh\ncat {tmp}/stream.jsonl\nsleep 1\n"
        f"cp .autopilot/usage.json {tmp}/mid 2>/dev/null\n"
    )
    ClaudeHarness("haiku", root).run("x", budget=1, on_event=lambda _: None)
    assert json.loads((tmp / "mid").read_text()) == w
