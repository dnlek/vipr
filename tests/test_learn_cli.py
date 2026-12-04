import io
import json

import pytest

from orchestrator.harness import knowledge
from vipr import learn_cli
from vipr.cli import main


def emb(texts):
    return [[float(len(t)), 1.0] for t in texts]


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "h.db")
    monkeypatch.setattr(learn_cli, "_embedder", lambda: emb)
    ids = {}
    for st in ("candidate", "trial", "active", "retired"):
        ids[st] = knowledge.add("k", "rule", [f"{st} text"], "src", emb, path, status=st)[0]
    return path, ids


def run(argv, db_path):
    return learn_cli.main_learn([*argv, "--db", db_path])


def test_pending_json_lists_candidate_and_trial(db, capsys):
    path, ids = db
    assert run(["pending", "--json"], path) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {r["id"] for r in rows} == {ids["candidate"], ids["trial"]}
    assert {"scope", "in_n", "in_wins", "out_n", "out_wins", "source"} <= set(rows[0])


def test_approve_reject_edit(db):
    path, ids = db
    run(["approve", ids["candidate"]], path)
    g = knowledge.get(ids["candidate"], path)
    assert g["status"] == "trial" and g["reviewed"].startswith("cli ")
    run(["reject", ids["trial"]], path)
    assert knowledge.get(ids["trial"], path)["status"] == "retired"
    run(["edit", ids["candidate"], "--text", "new words"], path)
    g = knowledge.get(ids["candidate"], path)
    assert g["text"] == "new words" and g["status"] == "trial" and g["dim"] == 2


def test_review_scripted(db, monkeypatch):
    path, ids = db
    monkeypatch.setattr(learn_cli, "_isatty", lambda: True)
    monkeypatch.setattr("sys.stdin", io.StringIO("a\nq\n"))
    assert run(["review"], path) == 0
    assert knowledge.get(ids["candidate"], path)["status"] == "trial"
    assert knowledge.get(ids["trial"], path)["status"] == "trial"


def test_review_no_tty_exits_2(db, monkeypatch, capsys):
    path, ids = db
    monkeypatch.setattr(learn_cli, "_isatty", lambda: False)
    assert run(["review"], path) == 2
    assert ids["candidate"] in capsys.readouterr().out


def test_knowledge_retire_and_scope(db, tmp_path, monkeypatch):
    path, ids = db
    main(["knowledge", "retire", ids["active"], "--db", path])
    assert knowledge.get(ids["active"], path)["status"] == "retired"
    f = tmp_path / "a.md"
    f.write_text("## x\nbody\n")
    monkeypatch.setattr("orchestrator.index.default_embedder", lambda: emb)
    main(
        ["knowledge", "add", "--kind", "k", "--type", "doc", "--scope", "s1", "--db", path, str(f)]
    )
    assert any(r["scope"] == "s1" for r in _all(path))


def _all(path):
    c = knowledge._conn(path)
    return [{"scope": r[0]} for r in c.execute("SELECT scope FROM knowledge")]
