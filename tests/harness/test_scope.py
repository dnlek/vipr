from types import SimpleNamespace

from orchestrator.harness import job as jobmod
from orchestrator.harness import knowledge, store


def fake_embed(texts):
    return [[1.0, 0.0] for _ in texts]


def seed(db):
    for s in ("a", "b", None):
        knowledge.add("k", "doc", [f"alpha rule {s}"], None, None, db=db, scope=s)


def texts(items):
    return sorted(i["text"] for i in items)


def test_search_scope_filters(tmp_path):
    db = str(tmp_path / "h.db")
    seed(db)
    a, _ = knowledge.search("k", "alpha rule", db=db, scope="a")
    assert texts(a) == ["alpha rule None", "alpha rule a"]
    n, _ = knowledge.search("k", "alpha rule", db=db)
    assert texts(n) == ["alpha rule None"]


def test_job_passes_scope_to_retrieval(tmp_path):
    db = str(tmp_path / "h.db")
    seed(db)
    j = jobmod.parse_job(
        {
            "v": 1, "op": "chat", "choices": [{"model": "m"}], "kind": "k",
            "prompt": "alpha rule", "task_id": "t", "scope": "a",
        }
    )
    assert j.scope == "a"
    block, _, _, _ = jobmod._knowledge(j, db)
    assert "rule a" in block and "rule None" in block and "rule b" not in block


def test_exemplar_carries_scope(tmp_path):
    db = str(tmp_path / "h.db")
    j = SimpleNamespace(
        task_id="t", kind="k", attempt=1, arm="a", prompt="alpha q", learn=True, scope="a"
    )
    store.record_calls(db, j, "j", [{"model": "m", "outcome": "ok"}], output="good")
    store.record_outcome(db, "t", 1, True, [], embed=fake_embed)
    ex = [r for r in knowledge.ls("k", db) if r["type"] == "exemplar"]
    assert len(ex) == 1 and knowledge.get(ex[0]["id"], db)["scope"] == "a"
