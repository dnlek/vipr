import sqlite3
from types import SimpleNamespace

from orchestrator.harness import knowledge, learn, store


def fake_embed(texts):
    return [[1.0, 0.0] if "alpha" in t else [0.0, 1.0] for t in texts]

def job(task="t1", attempt=1, learn=True, kind="summary", prompt="alpha q"):
    return SimpleNamespace(
        task_id=task, kind=kind, attempt=attempt, arm="a", prompt=prompt, learn=learn
    )

def call(db, j, output, kn=None):
    calls = [{"model": "m", "outcome": "ok"}]
    store.record_calls(db, j, "j", calls, output=output, knowledge_ids=kn)

def rows(db, sql):
    c = sqlite3.connect(db)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()

def test_fail_then_pass_makes_exemplar_and_lesson(tmp_path):
    db = str(tmp_path / "h.db")
    call(db, job(attempt=1), "bad")
    store.record_outcome(db, "t1", 1, False, ["too long"], embed=fake_embed)
    kid = knowledge.add("summary", "doc", ["alpha doc"], None, fake_embed, db=db)[0]
    call(db, job(attempt=2), "good", [kid])
    store.record_outcome(db, "t1", 2, True, [], embed=fake_embed)
    ex = [r for r in knowledge.ls("summary", db) if r["type"] == "exemplar"]
    assert len(ex) == 1 and ex[0]["status"] == "active" and "good" in ex[0]["text"]
    assert rows(db, "select kind, problems from lessons") == [("summary", '["too long"]')]
    assert [r["wins"] for r in knowledge.ls("summary", db) if r["id"] == kid] == [1]

def test_near_duplicate_bumps_wins(tmp_path):
    db = str(tmp_path / "h.db")
    for t in ("t1", "t2"):
        call(db, job(task=t), "out")
        store.record_outcome(db, t, 1, True, [], embed=fake_embed)
    ex = [r for r in knowledge.ls("summary", db) if r["type"] == "exemplar"]
    assert len(ex) == 1 and ex[0]["wins"] == 1
    assert rows(db, "select count(*) from lessons") == [(0,)]

def test_learn_false_stores_nothing(tmp_path):
    db = str(tmp_path / "h.db")
    call(db, job(learn=False), "out")
    store.record_outcome(db, "t1", 1, True, [], embed=fake_embed)
    assert knowledge.ls(None, db) == []
    assert rows(db, "select prompt, output from calls") == [(None, None)]

def test_cap_retires_least_used(tmp_path, monkeypatch):
    db = str(tmp_path / "h.db")
    monkeypatch.setattr(learn, "CAP", 2)

    def emb(texts):
        return [[1.0 if f"p{k}" in t else 0.0 for k in range(3)] for t in texts]

    for i in range(3):
        call(db, job(task=f"t{i}", prompt=f"p{i}"), "o")
        store.record_outcome(db, f"t{i}", 1, True, [], embed=emb)
    st = [r["status"] for r in knowledge.ls("summary", db)]
    assert sorted(st) == ["active", "active", "retired"]
