import io
import json
import sqlite3
import types

from orchestrator.harness import store
from orchestrator.harness.job import parse_job, run_job
from vipr.cli import main

BASE = {
    "v": 1,
    "op": "chat",
    "kind": "summary",
    "task_id": "t1",
    "attempt": 2,
    "arm": "a",
    "prompt": "hi",
    "choices": [{"model": "m/x"}],
}


def _stub(monkeypatch):
    def chat(messages, *, temperature, max_tokens, model, think):
        return types.SimpleNamespace(
            text="hello", prompt_tokens=5, completion_tokens=3, cost_usd=0.0012, cached_tokens=1
        )

    mod = types.SimpleNamespace(chat=chat, __name__="stub")
    monkeypatch.setattr("orchestrator.llm.resolve_provider_module", lambda p=None: mod)


def _rows(path, sql):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def test_chat_job_writes_call_row(monkeypatch, tmp_path):
    _stub(monkeypatch)
    db = str(tmp_path / "h.db")
    assert run_job(parse_job(BASE), db=db).ok
    rows = _rows(
        db, "select kind, task_id, attempt, arm, model, tokens_in, tokens_out, cost_usd from calls"
    )
    assert rows == [("summary", "t1", 2, "a", "m/x", 5, 3, 0.0012)]
    assert _rows(db, "pragma user_version") == [(store.SCHEMA_VERSION,)]
    assert _rows(db, "pragma journal_mode") == [("wal",)]


def test_outcome_job_writes_row(tmp_path):
    db = str(tmp_path / "h.db")
    job = {**BASE, "op": "outcome", "ok": False, "problems": ["too short"]}
    res = run_job(parse_job(job), db=db)
    assert res.to_dict() == {"ok": True, "calls": [], "knowledge_ids": []}
    ((task, attempt, ok, problems),) = _rows(
        db, "select task_id, attempt, ok, problems_json from outcomes"
    )
    assert (task, attempt, ok, json.loads(problems)) == ("t1", 2, 0, ["too short"])


def test_readonly_db_does_not_fail_job(monkeypatch, tmp_path, caplog):
    _stub(monkeypatch)
    db = tmp_path / "ro.db"
    sqlite3.connect(db).close()  # empty file, no schema
    db.chmod(0o444)
    tmp_path.chmod(0o555)  # no journal/wal files can be created either
    try:
        res = run_job(parse_job(BASE), db=str(db))
        out = run_job(parse_job({**BASE, "op": "outcome", "ok": True}), db=str(db))
    finally:
        tmp_path.chmod(0o755)
    assert res.ok and res.text == "hello" and out.ok
    assert "harness store write failed" in caplog.text


def test_db_path_resolution(monkeypatch, tmp_path):
    monkeypatch.setenv(store.ENV_DB, str(tmp_path / "env.db"))
    assert store.resolve_path() == tmp_path / "env.db"
    assert store.resolve_path(str(tmp_path / "flag.db")) == tmp_path / "flag.db"


def test_complete_cli_db_flag(monkeypatch, tmp_path, capsys):
    _stub(monkeypatch)
    db = str(tmp_path / "cli.db")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(BASE)))
    main(["complete", "--db", db])
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert _rows(db, "select count(*) from calls") == [(1,)]
