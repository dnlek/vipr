# ruff: noqa: E501
import http.client
import json
import os
import re
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from vipr.pilot import state as statemod
from vipr.pilot import view
from vipr.pilot.view import lanes

G = Path(__file__).parent / "golden"
STATE = json.loads((G / "lanes.json").read_text())


def test_lanes_match_goldens():
    for w in (40, 100):
        out = lanes(STATE, width=w, now=1000000)
        assert out == (G / f"lanes.{w}.txt").read_text()
        assert all(len(ln) <= w for ln in out.splitlines())


def test_lanes_colour_only_when_asked():
    assert "\033[31m" in lanes(STATE, width=100, now=1000000, color=True)
    assert "\033" not in lanes(STATE, width=100, now=1000000)


def test_lanes_empty_state():
    assert lanes({}, width=40, now=0) == "idle\nqueue -\nreview 0 · gates 0 · questions 0\n"


# -- hubline: ports of test/hubline.test.sh ---------------------------------------------------------

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


# elapsed (e.g. " · 1m2s") is wall-clock: the line is " tick running [· <elapsed>] · 5h 62%"
_TICK_5H = re.compile(r" tick running( · \S+)? · 5h 62%")


@pytest.fixture
def fx(tmp_path, monkeypatch):
    """Fresh project: 2 open steps + 5h usage 62%; tick/loop probes stubbed (FAKE_TICK / pgrep)."""
    monkeypatch.setattr(statemod, "_tick_pid", lambda: 123)
    monkeypatch.setattr(statemod, "_tick_etimes", lambda pid: None)
    monkeypatch.setattr(view, "_pgrep", lambda: True)
    a = tmp_path / ".autopilot"
    a.mkdir()
    (tmp_path / "todo.md").write_text(
        "# todo\n## Plan\n1. [ ] **#1 — x** (M)\n   a. [ ] **A** (S; sonnet): a\n   b. [ ] **B** (S; sonnet): b\n"
    )
    (a / "usage.json").write_text(json.dumps({"five_hour": {"utilization": 0.62, "resetsAt": int(time.time()) + 3600}}))

    def run(now=1000, color=False, **kw):
        out = view.hubline(tmp_path, now, **kw)
        return out if color else _ANSI_RE.sub("", out)

    run.root = tmp_path
    run.a = a
    return run


def _slots(fx, rows):
    (fx.a / "slots.json").write_text(json.dumps(rows))


def test_hubline_working(fx):
    _slots(fx, [{"id": "1", "desc": "coder: add the very long description of thing", "since": 1}])
    o = fx()
    assert " working · 1 agents · coder: add the very long desc" in o
    assert "5h 62%" in o and "⏭#" in o
    assert len(o.splitlines()[0]) <= 80


def test_hubline_lanes_and_queue_line(fx):
    now = int(time.time())
    _slots(fx, [{"id": "a", "desc": "code-writer: one", "since": now - 150}, {"id": "b", "desc": "code-writer: two", "since": now}])
    fx.root.joinpath("todo.md").write_text(
        "1. [ ] **#1 — x** (M)\n" + "".join(f"   {k}. [ ] **S{k}** (S; sonnet): x\n" for k in "abcde")
    )
    o = fx(now=now)
    lines = o.splitlines()
    assert sum(ln.startswith("│") for ln in lines) == 4 and lines.count("│ ·") == 2
    assert "│ code-writer: one · 2m" in o
    assert '⏭ next: #1 a "Sa" (S; sonnet) · #1 b "Sb" (S; sonnet) · +3 more' in o
    assert "⛔" not in o


def test_hubline_spinner_and_elapsed(fx):
    _slots(fx, [{"id": "a", "desc": "coder: x", "since": 5000 - 192}])
    assert fx(1000)[0] != fx(1001)[0] and fx(1000)[0] in _FRAMES
    assert "│ coder: x · 3m12s" in fx(5000)
    assert "│ coder: x · 1h0m0s" in fx(5000 + 3600 - 192)


def test_hubline_idle_is_static_two_lines(fx):
    _slots(fx, [])
    fx.root.joinpath("todo.md").write_text("1. [x] **#1 — x** (M)\n")
    for t in (1000, 1001):
        assert fx(t).startswith("● idle")
    assert len(fx().splitlines()) == 2  # status + hint


def test_hubline_stop_is_one_line(fx):
    (fx.a / "STOP").touch()
    assert fx().splitlines() == ["■ stopped (STOP file: rm .autopilot/STOP)"]
    assert "\033[31m" in fx(color=True)


def test_hubline_tick_running_and_elapsed(fx):
    _slots(fx, [])
    o = fx()
    assert _TICK_5H.search(o)
    assert o[0] in _FRAMES and o.splitlines()[0][1:].startswith(" tick")
    st = view.build_state(fx.root, "2026-01-01", 5000)
    st["tick"] = {"pid": 1, "last": "", "since": 5000 - 192}
    assert " tick running · 3m12s · 5h 62%" in fx(5000, st=st)
    st["tick"]["since"] = 9000 - 3600
    assert " tick running · 1h0m0s · 5h 62%" in fx(9000, st=st)
    st["tick"] = None
    assert not re.search(r" · [0-9]+[ms] · 5h", fx(5000, st=st))


def test_hubline_git_branch_and_dirty(fx):
    _slots(fx, [])
    st = view.build_state(fx.root, "2026-01-01", 5000)
    st["tick"] = {"pid": 1, "last": "", "since": 5000 - 192}
    st["git"] = {"branch": "feat/x", "dirty": 3}
    assert " · ⎇ feat/x ±3 · 5h 62%" in fx(5000, st=st)
    st["git"] = {"branch": "feat/x", "dirty": 0}
    o = fx(5000, st=st)
    assert "⎇ feat/x · 5h" in o and "±" not in o
    del st["git"]
    assert "⎇" not in fx(5000, st=st)


def test_hubline_no_loop_and_pid_file(fx, monkeypatch):
    monkeypatch.setattr(view, "_pgrep", lambda: False)
    assert fx().splitlines() == ["■ no loop: run autopilot"]
    (fx.a / "loop.pid").write_text("999999\n")
    assert fx().splitlines() == ["■ no loop: run autopilot"]  # dead pid beats nothing
    (fx.a / "loop.pid").write_text(f"{os.getpid()}\n")
    assert _TICK_5H.search(fx())
    (fx.a / "STOP").touch()
    assert fx().startswith("■ stopped")


def test_hubline_tick_elapsed_shown(fx, monkeypatch):
    monkeypatch.setattr(statemod, "_tick_etimes", lambda pid: 65)
    assert " tick running · 1m5s · 5h 62%" in fx()


def test_hubline_slots_without_tick_is_working(fx, monkeypatch):
    monkeypatch.setattr(view, "_pgrep", lambda: False)
    _slots(fx, [{"id": "1", "desc": "coder: x", "since": 1}])
    assert " working · 1 agents · coder: x · 5h 62%" in fx()


def test_hubline_idle_nothing_runnable(fx):
    _slots(fx, [])
    fx.root.joinpath("todo.md").write_text("1. [ ] **#1 — x** (M)\n   a. [ ] **G** (S; sonnet): needs user\n")
    (fx.a / "why-idle").write_text("12:00 nothing runnable: 1 gated, 0 waiting\n")
    o = fx()
    assert "● idle · nothing runnable: gated" in o
    assert "→ /approve" in o
    assert "last tick: nothing runnable: 1 gated" in o


def test_hubline_null_desc(fx):
    _slots(fx, [{"id": "1", "since": 1}])
    assert " working · 1 agents ·  · 5h 62%" in fx()


def test_hubline_state_error_logged(fx, monkeypatch):
    def boom(*a):
        raise RuntimeError("boom")

    monkeypatch.setattr(view, "build_state", boom)
    fx()
    assert "boom" in (fx.a / "hubline.err").read_text()


def test_hubline_hint_and_osc8_link(fx):
    _slots(fx, [{"id": "1", "desc": "c: x", "since": 1}])
    o = fx()
    assert "\x1b]8;;" not in o
    assert "stop: touch .autopilot/STOP · wake: touch .autopilot/WAKE · force: touch .autopilot/FORCE · queue: click ⏭" in o
    (fx.a / "ui.url").write_text("http://127.0.0.1:8123\n")
    assert "\x1b]8;;http://127.0.0.1:8123" in fx()


def test_hubline_blocked_breakdown_and_links(fx):
    _slots(fx, [])
    fx.root.joinpath("todo.md").write_text(
        "1. [ ] **#1 — x** (M)\n"
        + "".join(f"   {k}. [ ] **Q{k}** (S; sonnet): x\n" for k in "abcd")
        + "   e. [ ] **W** (S; sonnet; needs a): x\n"
        + "".join(f"   {k}. [ ] **G{k}** (S; sonnet): needs user\n" for k in "fgh")
        + "   i. [~] **R** (S; sonnet): x\n"
    )
    o = fx()
    assert "⛔ 5 blocked: 1 failed review · 3 gated (needs approval) · 1 waits on a → /approve · /unblock" in o
    assert "+2 more" in o and "\x1b]8;;" not in o
    (fx.a / "ui.url").write_text("http://127.0.0.1:8123\n")
    raw = fx(color=True)
    assert "\x1b]8;;http://127.0.0.1:8123#blocked\x1b\\⛔ 5 blocked" in raw
    assert "\x1b]8;;http://127.0.0.1:8123#queue" in raw


def test_hubline_picked_lanes(fx):
    _slots(fx, [])
    fx.root.joinpath("todo.md").write_text(
        "1. [ ] **#1 — x** (M)\n   a. [ ] **Merge origin/main** (approved 2026-11-19) (S; sonnet): x\n"
        "   b. [ ] **Second** (S; sonnet): x\n   c. [ ] **Third** (S; sonnet): x\n"
    )
    assert fx().splitlines().count("│ ·") == 4
    (fx.a / "picked.json").write_text(
        json.dumps([{"id": "#1 a", "name": "Merge origin/main", "since": 5000 - 240}, {"id": "#1 b", "name": "Second", "since": 5000}])
    )
    o = fx(5000)
    assert "│ #1 a Merge origin/main · 4m0s" in o and "│ #1 b Second · 0s" in o
    assert o.splitlines().count("│ ·") == 2
    assert '"Second"' not in o and '#1 a "' not in o and "(approved" not in o


# -- board: port of test/render.test.sh -------------------------------------------------------------

def test_board_html(tmp_path):
    (tmp_path / ".autopilot/commands").mkdir(parents=True)
    (tmp_path / ".autopilot/commands/edits-result.jsonl").write_text('{"op":"move","id":"#1 b","result":"applied"}\n')
    st = {"base": "abc123def456", "done": [{"id": "#1 e", "name": "Done </script>"}], "running": [{"id": "#1 a", "desc": "x", "since": 1}],
          "queue": [{"id": "#1 b", "name": "Waiter", "meta": "(S)"}], "blocked": [{"id": "#1 c", "name": "Gated", "why": "gated"}],
          "usage": {"five": {"pct": 1, "cap": 80}, "week": {"pct": 2, "cap": 85}}}
    assert view.board(tmp_path, st) == ".autopilot/board.html"
    h = (tmp_path / ".autopilot/board.html").read_text()
    for t in ("Done", "Running", "Next", "Blocked"):
        assert f"<h2>{t} " in h
    d = json.loads(re.search(r'<script type="application/json" id="state">(.*?)</script>', h, re.S).group(1).replace("<\\/", "</"))
    assert d["base"] == "abc123def456" and d["done"][0]["name"] == "Done </script>"
    assert d["edits"][0]["result"] == "applied"
    assert "db." in h and "fetch(" not in h.lower()
    ok = ("https://cdn.jsdelivr.net", "https://cdnjs.cloudflare.com", "https://unpkg.com")
    assert all(x in ok for x in re.findall(r"<script[^>]*src=[\"']?(https?://[^/\"' >]+)", h))


# -- ui: port of test/ui.test.sh --------------------------------------------------------------------

KEY = "k3y"
_STATE = json.dumps({"slots": 4, "running": [], "tick": None, "queue": [], "blocked": [], "review": 0, "gates": 0, "questions": 0, "releases": [], "stop": False, "usage": {}, "log": []}).encode()



@pytest.fixture
def srv(tmp_path):
    s = ThreadingHTTPServer(("127.0.0.1", 0), view.make_handler(lambda: _STATE, tmp_path, KEY))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    port = s.server_address[1]

    def req(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, r

    req.root = tmp_path
    yield req
    s.shutdown()
    s.server_close()


JSON = {"Content-Type": "application/json"}
MV = '{"op":"move","id":"#3 a","before":"#4","base":"abc123"}'


def test_ui_key_gating_and_state(srv):
    assert srv("GET", "/state.json")[0] == 403
    assert srv("GET", "/")[0] == 403
    assert srv("GET", "/state.json?key=bad")[0] == 403
    st, body, _ = srv("GET", f"/state.json?key={KEY}")
    assert st == 200 and {"slots", "running", "tick", "queue", "blocked", "review", "gates", "questions", "releases", "stop", "usage", "log"} <= json.loads(body).keys()
    st, body, r = srv("GET", f"/?key={KEY}")
    assert b"<html" in body.lower() and r.getheader("Set-Cookie")
    for h in ("Done", "Running", "Next", "Blocked"):
        assert f"<h2>{h}".encode() in body
    assert srv("GET", "/state.json", headers={"Cookie": f"key={KEY}"})[0] == 200


def test_ui_post_rejections_write_nothing(srv):
    e = srv.root / ".autopilot/commands/edits.jsonl"
    assert srv("POST", "/edit", MV, JSON)[0] == 403
    assert srv("POST", "/edit?key=bad", MV, JSON)[0] == 403
    assert srv("POST", "/wake", None, JSON)[0] == 403
    assert not e.exists() and not (srv.root / ".autopilot/WAKE").exists()
    p = f"/edit?key={KEY}"
    assert srv("POST", p, MV, {"Content-Type": "text/plain"})[0] == 400
    for bad in ('{"op":"rm","id":"#3"}', '{"op":"skip","id":"#3; rm -rf /"}', '{"op":"skip","id":"#3\\n"}',
                '{"op":"note","text":"' + "x" * 501 + '"}', "notjson"):
        assert srv("POST", p, bad, JSON)[0] == 400, bad
    assert not e.exists()


def test_ui_edit_wake_and_edits(srv):
    e = srv.root / ".autopilot/commands/edits.jsonl"
    assert srv("POST", f"/edit?key={KEY}", MV, JSON)[0] == 200
    assert srv("POST", "/edit", '{"op":"note","text":"hi"}', {**JSON, "Cookie": f"key={KEY}"})[0] == 200
    lines = e.read_text().splitlines()
    assert len(lines) == 2
    d = json.loads(lines[0])
    assert (d["op"], d["id"], d["before"], d["base"]) == ("move", "#3 a", "#4", "abc123")
    assert srv("POST", f"/wake?key={KEY}", "{}", JSON)[0] == 200
    assert (srv.root / ".autopilot/WAKE").exists()
    (srv.root / ".autopilot/edits-result.jsonl").write_text("".join(f'{{"n":{i}}}\n' for i in range(1, 7)))
    assert [r["n"] for r in json.loads(srv("GET", f"/edits?key={KEY}")[1])] == [2, 3, 4, 5, 6]


def test_hubline_loop_sleeping_with_queue_is_not_tick_running(fx, monkeypatch):
    # trainzit 2026-12-04: loop napping after a tick, #8 b queued; statusline said "tick running"
    monkeypatch.setattr(statemod, "_tick_pid", lambda: None)
    _slots(fx, [])
    o = fx()
    assert "tick running" not in o
    assert o.startswith("● between ticks · next: #1 a · 5h 62%")
