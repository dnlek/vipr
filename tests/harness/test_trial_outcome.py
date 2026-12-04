import time
from types import SimpleNamespace

import pytest

from orchestrator.harness import knowledge, learn, notify, store


@pytest.fixture
def sent(monkeypatch):
    ev = []
    monkeypatch.setattr(notify, "send", lambda e, db=None: ev.append(e))
    return ev


def seed(db, in_n, in_wins, out_n, out_wins, type_="rule", status="trial"):
    id_ = knowledge.add("k", type_, ["x"], None, None, db=db, status=status)[0]
    conn = knowledge._conn(db)
    with conn:
        conn.execute(
            "UPDATE knowledge SET in_n=?, in_wins=?, out_n=?, out_wins=? WHERE id=?",
            (in_n, in_wins, out_n, out_wins, id_),
        )
    return id_


def outcome(db, id_, ok, side="in", attempt=1, task="t"):
    job = SimpleNamespace(task_id=task, kind="k", attempt=attempt, arm=None, prompt="p", learn=True)
    ids, held = ([id_], []) if side == "in" else ([], [id_])
    if side == "both":
        ids = held = [id_]
    store.record_calls(db, job, "j", [{"model": "m"}], "o", ids, held)
    store.record_outcome(db, task, attempt, ok, [])


def status(db, id_):
    return (
        knowledge._conn(db).execute("SELECT status FROM knowledge WHERE id=?", (id_,)).fetchone()[0]
    )


def test_promoted_when_included_better(tmp_path, sent):
    db = str(tmp_path / "h.db")
    id_ = seed(db, 19, 19, 20, 5)
    outcome(db, id_, True)
    assert status(db, id_) == "active"
    assert [e["event"] for e in sent] == ["promoted"] and sent[0]["lift"] > 0


def test_retired_when_included_worse(tmp_path, sent):
    db = str(tmp_path / "h.db")
    id_ = seed(db, 19, 2, 20, 18)
    outcome(db, id_, False)
    assert status(db, id_) == "retired"
    assert [e["event"] for e in sent] == ["retired"] and sent[0]["reason"] == "trial"


def test_failed_outcome_counts_both_sides(tmp_path, sent):
    db = str(tmp_path / "h.db")
    id_ = seed(db, 0, 0, 0, 0)
    outcome(db, id_, False, "both")
    r = (
        knowledge._conn(db)
        .execute("SELECT in_n, in_wins, out_n, out_wins FROM knowledge")
        .fetchone()
    )
    assert tuple(r) == (1, 0, 1, 0)


def test_expire(tmp_path, sent):
    db = str(tmp_path / "h.db")
    old, new, doc = (seed(db, 0, 0, 0, 0, t, "active") for t in ("rule", "exemplar", "doc"))
    conn = knowledge._conn(db)
    now = time.time()
    with conn:
        for id_, d in ((old, 61), (new, 59), (doc, 61)):
            conn.execute("UPDATE knowledge SET created=? WHERE id=?", (now - d * 86400, id_))
    assert learn.expire(db) == 1
    assert (status(db, old), status(db, new), status(db, doc)) == ("retired", "active", "active")
    assert [e["reason"] for e in sent] == ["unused"]
