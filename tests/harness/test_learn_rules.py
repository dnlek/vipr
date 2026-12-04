import json

import pytest

from orchestrator import config
from orchestrator.harness import knowledge, learn, store


def emb(texts):
    out = []
    for t in texts:
        if "alpha" in t:
            out.append([1.0, 0.0, 0.0])
        elif "beta" in t:
            out.append([0.0, 1.0, 0.0])
        else:
            out.append([0.0, 0.0, 1.0])
    return out


def lessons(db, n, scopes=None, text="alpha problem"):
    c = store._connect(store.resolve_path(db))
    with c:
        for i in range(n):
            sc = scopes[i] if scopes else None
            c.execute(
                "INSERT INTO lessons(kind, problems, ts, scope, task_id) VALUES(?,?,?,?,?)",
                ("k", json.dumps([text]), 0.0, sc, f"t{i}"),
            )


def rules(db):
    return [r for r in knowledge.ls("k", db) if r["type"] == "rule"]


@pytest.fixture(autouse=True)
def policy(monkeypatch):
    monkeypatch.setattr(
        config, "harness_learn", lambda: {"approve": {"rule": "ask"}, "trial_min": 20}
    )


def stub(prompt):
    return "Always cite sources."


def test_three_lessons_make_one_candidate(tmp_path):
    db = str(tmp_path / "h.db")
    lessons(db, 3)
    ids = learn.distill(db, stub, emb)
    r = rules(db)
    assert len(ids) == 1 and len(r) == 1
    assert r[0]["status"] == "candidate" and r[0]["text"] == "Always cite sources."
    assert learn.distill(db, stub, emb) == []  # lessons consumed


def test_two_lessons_make_none(tmp_path):
    db = str(tmp_path / "h.db")
    lessons(db, 2)
    assert learn.distill(db, stub, emb) == [] and rules(db) == []


def test_dissimilar_lessons_do_not_cluster(tmp_path):
    db = str(tmp_path / "h.db")
    lessons(db, 2)
    lessons(db, 1, text="beta problem")
    assert learn.distill(db, stub, emb) == []


def test_close_rule_gets_merge_candidate_and_approval_retires_old(tmp_path):
    db = str(tmp_path / "h.db")
    old = knowledge.add("k", "rule", ["alpha old rule"], None, emb, db, status="active")[0]
    lessons(db, 3)
    seen = []
    new = learn.distill(db, lambda p: seen.append(p) or "merged rule", emb)[0]
    row = knowledge.get(new, db)
    assert "alpha old rule" in seen[0]
    assert row["status"] == "candidate" and row["source"].startswith(f"replaces:{old};lessons:")
    assert knowledge.get(old, db)["status"] == "active"
    learn.approve(new, "cli", db)
    assert knowledge.get(old, db)["status"] == "retired"
    assert knowledge.get(new, db)["status"] == "trial"


def test_scope_common_or_global(tmp_path):
    db = str(tmp_path / "h.db")
    lessons(db, 3, ["a", "a", "a"])
    r = knowledge.get(learn.distill(db, stub, emb)[0], db)
    assert r["scope"] == "a"
    db2 = str(tmp_path / "h2.db")
    lessons(db2, 3, ["a", "b", "a"])
    assert knowledge.get(learn.distill(db2, stub, emb)[0], db2)["scope"] is None


def test_auto_policy_goes_to_trial(tmp_path, monkeypatch):
    monkeypatch.setattr(
        config, "harness_learn", lambda: {"approve": {"rule": "auto"}, "trial_min": 20}
    )
    db = str(tmp_path / "h.db")
    lessons(db, 3)
    assert knowledge.get(learn.distill(db, stub, emb)[0], db)["status"] == "trial"
