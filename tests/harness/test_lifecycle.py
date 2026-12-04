import sqlite3

from orchestrator.harness import knowledge, store


def fake_embed(texts):
    return [[float(len(t)), 1.0] for t in texts]


V3_KNOWLEDGE = """
CREATE TABLE knowledge (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active', text TEXT NOT NULL, source TEXT, dim INTEGER,
    vector BLOB, uses INTEGER NOT NULL DEFAULT 0, wins INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL);
"""
V3_CALLS = (
    "CREATE TABLE calls(id INTEGER PRIMARY KEY, ts REAL, job_id TEXT, task_id TEXT, kind TEXT,"
    " attempt INTEGER, arm TEXT, model TEXT, provider TEXT, tokens_in INTEGER, tokens_out INTEGER,"
    " cached INTEGER, reasoning INTEGER, cost_usd REAL, estimate_usd REAL, ms INTEGER,"
    " outcome TEXT, prompt TEXT, output TEXT, knowledge_ids TEXT);"
    "CREATE TABLE lessons(kind TEXT, problems TEXT, ts REAL);"
)


def cols(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_v3_db_upgrades_in_place(tmp_path):
    p = tmp_path / "v3.db"
    raw = sqlite3.connect(p)
    raw.executescript(V3_KNOWLEDGE + V3_CALLS)
    raw.executemany(
        "INSERT INTO knowledge(id, kind, type, status, text, created) VALUES(?,?,?,?,?,1)",
        [("a", "k", "doc", "proposed", "one"), ("b", "k", "doc", "active", "two")],
    )
    raw.execute("PRAGMA user_version=3")
    raw.commit()
    raw.close()

    items = {i["id"]: i for i in knowledge.ls(db=str(p))}
    assert items["a"]["status"] == "candidate" and items["a"]["text"] == "one"
    assert items["b"]["status"] == "active"
    conn = store._connect(p)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
    assert {"scope", "in_n", "in_wins", "out_n", "out_wins", "last_used", "reviewed"} <= cols(
        conn, "knowledge"
    )
    assert {"scope", "held_out"} <= cols(conn, "calls")
    assert {"scope", "task_id"} <= cols(conn, "lessons")
    assert conn.execute("SELECT count(*) FROM notices").fetchone()[0] == 0


def test_fresh_db_is_v4(tmp_path):
    conn = store._connect(tmp_path / "new.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
    assert "reviewed" in cols(conn, "knowledge")


def test_add_defaults_per_type_and_scope():
    d, e, r = (knowledge.add("k", t, ["x " + t])[0] for t in ("doc", "exemplar", "rule"))
    assert [knowledge.get(i)["status"] for i in (d, e, r)] == ["active", "candidate", "candidate"]
    s = knowledge.add("k", "doc", ["scoped"], scope="a")[0]
    assert knowledge.get(s)["scope"] == "a"
    assert knowledge.STATUSES == ("candidate", "trial", "active", "retired")


def test_set_status_and_edit_round_trip():
    i = knowledge.add("k", "rule", ["short"], embed=fake_embed)[0]
    knowledge.set_status(i, "active", "dan")
    got = knowledge.get(i)
    assert got["status"] == "active" and got["reviewed"].startswith("dan 20")
    knowledge.edit(i, "much longer text", fake_embed, "ann")
    got = knowledge.get(i)
    assert got["text"] == "much longer text" and got["reviewed"].startswith("ann ")
    assert knowledge._unpack(got["vector"]) == [16.0, 1.0]
    assert knowledge.get("nope") is None


def test_bump_uses_sets_last_used():
    i = knowledge.add("k", "doc", ["t"])[0]
    assert knowledge.get(i)["last_used"] is None
    knowledge.bump_uses([i])
    got = knowledge.get(i)
    assert got["uses"] == 1 and got["last_used"] > 0
