import sqlite3
from types import SimpleNamespace

from orchestrator import config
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
    assert len(ex) == 1 and ex[0]["status"] == "trial" and "good" in ex[0]["text"]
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
    assert sorted(st) == ["retired", "trial", "trial"]


def _policy(monkeypatch, approve):
    monkeypatch.setattr(
        config, "harness_learn", lambda: {"approve": approve}
    )


def _status(db, monkeypatch, approve):
    _policy(monkeypatch, approve)
    call(db, job(), "out")
    store.record_outcome(db, "t1", 1, True, [], embed=fake_embed)
    return [r for r in knowledge.ls("summary", db) if r["type"] == "exemplar"]


def test_ask_policy_leaves_candidate(tmp_path, monkeypatch):
    ex = _status(str(tmp_path / "h.db"), monkeypatch, {"exemplar": "ask"})
    assert [r["status"] for r in ex] == ["candidate"]
    assert ex[0]["source"] == "outcome:t1:1"


def test_string_policy_applies_to_exemplars(tmp_path, monkeypatch):
    ex = _status(str(tmp_path / "h.db"), monkeypatch, {"exemplar": "queue", "rule": "queue"})
    assert [r["status"] for r in ex] == ["candidate"]


def test_duplicate_of_trial_bumps_wins(tmp_path):
    db = str(tmp_path / "h.db")
    for t in ("t1", "t2"):
        call(db, job(task=t), "out")
        store.record_outcome(db, t, 1, True, [], embed=fake_embed)
    ex = [r for r in knowledge.ls("summary", db) if r["type"] == "exemplar"]
    assert [(r["status"], r["wins"]) for r in ex] == [("trial", 1)]


def test_harness_learn_defaults_and_string(monkeypatch):
    monkeypatch.setattr(config, "load_config_file", lambda _d: {})
    assert config.harness_learn() == {
        "approve": {"exemplar": "auto", "rule": "ask"},
        "trial_share": 0.2, "trial_min": 20, "expire_days": 60,
    }
    monkeypatch.setattr(
        config, "load_config_file", lambda _d: {"harness": {"learn": {"approve": "queue"}}}
    )
    assert config.harness_learn()["approve"] == {"exemplar": "queue", "rule": "queue"}

def test_exemplar_keeps_short_prompt_and_full_output(tmp_path):
    from orchestrator.index import _encoding

    db = str(tmp_path / "h.db")
    out = "answer " * 300
    call(db, job(prompt="alpha " * 1000), out)
    store.record_outcome(db, "t1", 1, True, [], embed=fake_embed)
    [ex] = [r for r in knowledge.ls("summary", db) if r["type"] == "exemplar"]
    task = ex["text"].split("\nAnswer:\n")[0].removeprefix("Task: ")
    assert len(_encoding().encode(task)) <= 80
    assert ex["text"].endswith(out)
