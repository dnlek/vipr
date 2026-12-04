import json
import subprocess
from types import SimpleNamespace

from orchestrator.harness import knowledge, learn, notify, store

PENDING = {
    "event": "pending", "n": 3, "by_type": {"exemplar": 2, "rule": 1},
    "review": "vipr learn review",
}  # fmt: skip


def cfg(monkeypatch, **n):
    monkeypatch.setattr(notify, "_cfg", lambda: n)


def run_spy(monkeypatch, fail=False):
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        if fail:
            raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(notify.subprocess, "run", run)
    return calls


def test_command_gets_json_stdin(monkeypatch, tmp_path):
    cfg(monkeypatch, kind="command", command="cat")
    calls = run_spy(monkeypatch)
    notify.send(PENDING, str(tmp_path / "h.db"))
    cmd, kw = calls[0]
    assert cmd == "cat" and kw["shell"] and kw["timeout"] == 10
    assert json.loads(kw["input"]) == PENDING


def test_pending_rate_limited(monkeypatch, tmp_path, capsys):
    cfg(monkeypatch)
    db = str(tmp_path / "h.db")
    notify.send(PENDING, db)
    notify.send(PENDING, db)
    err = capsys.readouterr().err
    assert err == "vipr learn: 3 pending (exemplar 2, rule 1) → vipr learn review\n"


def test_promoted_always(monkeypatch, tmp_path, capsys):
    cfg(monkeypatch)
    ev = {"event": "promoted", "id": "x", "kind": "k", "type": "rule", "lift": 0.1}
    notify.send(ev, str(tmp_path / "h.db"))
    notify.send(ev, str(tmp_path / "h.db"))
    assert capsys.readouterr().err.count("promoted") == 2


def test_failing_command_does_not_raise(monkeypatch, tmp_path, capsys):
    cfg(monkeypatch, kind="command", command="false")
    run_spy(monkeypatch, fail=True)
    notify.send(PENDING, str(tmp_path / "h.db"))
    assert "notify command failed" in capsys.readouterr().err


def test_both_kinds(monkeypatch, tmp_path, capsys):
    cfg(monkeypatch, kind=["stderr", "command"], command="x")
    calls = run_spy(monkeypatch)
    notify.send(PENDING, str(tmp_path / "h.db"))
    assert len(calls) == 1 and "pending" in capsys.readouterr().err


def test_on_pass_ask_sends_one_pending(monkeypatch, tmp_path):
    db = str(tmp_path / "h.db")
    monkeypatch.setattr(learn.config, "harness_learn", lambda: {"approve": {"exemplar": "ask"}})
    sent = []
    monkeypatch.setattr(learn.notify, "send", lambda ev, d=None: sent.append(ev))
    j = SimpleNamespace(
        task_id="t", kind="summary", attempt=1, arm="a", prompt="SECRET p", learn=True
    )
    store.record_calls(db, j, "j", [{"model": "m", "outcome": "ok"}], output="SECRET o")
    learn.on_pass(db, "t", 1, None)
    assert len(sent) == 1
    assert sent[0]["n"] == 1 and sent[0]["by_type"] == {"exemplar": 1}
    assert "SECRET" not in json.dumps(sent[0])
    assert knowledge.ls("summary", db)[0]["status"] == "candidate"


def _cands(db, n=2):
    ids = []
    for i in range(n):
        ids += knowledge.add(
            "summary", "exemplar", [f"line1 {i}\nline2"], f"outcome:t{i}:1", None, db, scope="s"
        )
    return ids


def test_gate_packets_written_and_removed(monkeypatch, tmp_path):
    db = str(tmp_path / "h.db")
    gates = tmp_path / "gates"
    gates.mkdir()
    cfg(monkeypatch, kind="gate", gates=str(gates))
    a, b = _cands(db)
    notify.send(PENDING, db)
    assert sorted(p.name for p in gates.iterdir()) == sorted([f"learn-{a}.md", f"learn-{b}.md"])
    t = (gates / f"learn-{a}.md").read_text()
    for s in (
        "kind: learning",
        f"step: learn-{a}",
        "ask: Learned exemplar for `summary`, scope s: approve it?",
        "text: |\n  line1 0\n  line2", "outcome:t0:1", "trial: in 0/0, out 0/0",
        f"vipr learn approve {a}", f"vipr learn reject {a}", f"vipr learn edit {a} --text",
    ):  # fmt: skip
        assert s in t
    knowledge.set_status(a, "trial", "u", db)
    notify.send(PENDING, db)
    assert [p.name for p in gates.iterdir()] == [f"learn-{b}.md"]


def test_gate_without_dir_is_silent(monkeypatch, tmp_path):
    db = str(tmp_path / "h.db")
    monkeypatch.chdir(tmp_path)
    cfg(monkeypatch, kind="gate")
    _cands(db)
    notify.send(PENDING, db)
    assert not (tmp_path / ".autopilot").exists()
