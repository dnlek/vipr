import hashlib
import json
import sqlite3
from types import SimpleNamespace

from orchestrator.harness import knowledge, store


def fake_embed(texts):
    return [[1.0, 0.0] if "alpha" in t else [0.0, 1.0] for t in texts]


def bucket(task, id_):
    return hashlib.sha256(f"{task}:{id_}".encode()).digest()[0] / 256


def setup(db):
    act = knowledge.add("k", "rule", ["alpha plain"], None, fake_embed, db=db, status="active")[0]
    tri = knowledge.add("k", "rule", ["alpha quokka"], None, fake_embed, db=db, status="trial")[0]
    return act, tri


def search(db, task):
    return knowledge.search(
        "k", "quokka", 1, 500, embed=fake_embed, db=db, task_id=task, trial_share=0.2
    )


def test_trial_split_is_stable_and_slot_goes_to_next(tmp_path):
    db = str(tmp_path / "h.db")
    act, tri = setup(db)
    ins = [t for t in (f"t{i}" for i in range(200)) if bucket(t, tri) < 0.2]
    outs = [t for t in (f"t{i}" for i in range(200)) if bucket(t, tri) >= 0.2]
    assert ins and outs
    for t in ins:
        items, held = search(db, t)
        assert [i["id"] for i in items] == [tri] and held == []
    for t in outs[:5]:
        for _ in range(2):  # same task, every attempt
            items, held = search(db, t)
            assert [i["id"] for i in items] == [act] and held == [tri]


def test_active_never_held_out(tmp_path):
    db = str(tmp_path / "h.db")
    act, _ = setup(db)
    for i in range(50):
        _, held = knowledge.search(
            "k", "plain", 5, 500, embed=fake_embed, db=db, task_id=f"t{i}", trial_share=0.0
        )
        assert act not in held


def test_held_out_lands_on_call_row(tmp_path):
    db = str(tmp_path / "h.db")
    j = SimpleNamespace(task_id="t", kind="k", attempt=1, arm=None, prompt="p", learn=True)
    store.record_calls(
        db, j, "j", [{"model": "m", "outcome": "ok"}], knowledge_ids=["a"], held_out=["x"]
    )
    c = sqlite3.connect(db)
    row = c.execute("select knowledge_ids, held_out from calls").fetchone()
    c.close()
    assert (json.loads(row[0]), json.loads(row[1])) == (["a"], ["x"])
