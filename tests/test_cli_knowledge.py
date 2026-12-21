import pytest

from orchestrator.harness import knowledge
from vipr.cli import main_knowledge

FIXTURE = """\
- [executor] Check git status before committing (n=4, last=2026-11-19, used=never)
- [route] size S kind lint: start haiku (n=5, last=2026-11-19, used=never)
- [scout:deps] Pin versions exactly (n=2, last=2026-11-18, used=never)
"""


@pytest.fixture(autouse=True)
def fake_embedder(monkeypatch):
    monkeypatch.setattr("orchestrator.index.default_embedder", lambda: None)


def test_import_twice_is_idempotent_and_show_prints(tmp_path, capsys):
    db = str(tmp_path / "h.db")
    f = tmp_path / "learned.md"
    f.write_text(FIXTURE)
    main_knowledge(["import-learned", str(f), "--db", db])
    main_knowledge(["import-learned", str(f), "--db", db])
    rows = knowledge.ls(None, db)
    assert len(rows) == 3
    assert {(r["kind"], r["type"], r["status"], r["source"]) for r in rows} == {
        ("executor", "rule", "active", "learned.md"),
        ("route", "rule", "active", "learned.md"),
        ("scout:deps", "rule", "active", "learned.md"),
    }
    assert "(n=" not in rows[0]["text"]
    capsys.readouterr()
    main_knowledge(["show", "--kind", "executor", "--db", db, "--query", "git"])
    assert capsys.readouterr().out.strip() == (
        "Known for this task:\n- Check git status before committing"
    )


def test_show_empty_prints_nothing(tmp_path, capsys):
    main_knowledge(["show", "--kind", "executor", "--db", str(tmp_path / "h.db")])
    assert capsys.readouterr().out == ""


def test_add_status(tmp_path):
    db = str(tmp_path / "h.db")
    f = tmp_path / "r.md"
    f.write_text("## a\nrule text\n")
    args = ["add", "--kind", "k", "--type", "rule", "--status", "trial", str(f), "--db", db]
    main_knowledge(args)
    assert knowledge.ls("k", db)[0]["status"] == "trial"


def test_import_same_rule_in_two_scopes(tmp_path):
    db = str(tmp_path / "h.db")
    f = tmp_path / "learned.md"
    f.write_text(FIXTURE)
    for scope in ("a", "b", "b"):
        main_knowledge(["import-learned", str(f), "--scope", scope, "--db", db])
    assert [r["scope"] for r in knowledge.ls("executor", db)] == ["a", "b"]
