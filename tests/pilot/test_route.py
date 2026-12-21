import json
from types import SimpleNamespace

from orchestrator.harness import router, store
from vipr.pilot.route import route


def proj(tmp_path, cfg=None):
    (tmp_path / ".autopilot").mkdir()
    if cfg is not None:
        (tmp_path / ".autopilot" / "config.json").write_text(json.dumps(cfg))
    return tmp_path


def step(tag):
    return SimpleNamespace(text=f"a. [ ] **x** (M; {tag}; ok): body")


def tid():
    n = 0
    while router.explores(f"#1 t{n}"):
        n += 1
    return f"#1 t{n}"


def seed(db, kind, model, n, wins, cost):
    for i in range(n):
        job = SimpleNamespace(
            task_id=f"{model}-{i}", kind=kind, attempt=1, arm=None,
            prompt="p", learn=False, scope=None,
        )
        store.record_calls(db, job, f"j{model}{i}", [{"model": model, "cost_usd": cost}])
        store.record_outcome(db, job.task_id, 1, i < wins, [])


def test_no_db_ladder_unchanged(tmp_path):
    root, db = proj(tmp_path), tmp_path / "none.db"
    r = route(root, [{"id": tid()}], {}, str(db))
    assert (r[0]["model"], r[0]["ladder"]) == ("haiku", ["sonnet", "opus"])
    assert not db.exists()


def test_floor_default_trims_to_tag(tmp_path):
    t = tid()
    r = route(proj(tmp_path), [{"id": t}], {t: step("sonnet")}, str(tmp_path / "n.db"))
    assert (r[0]["model"], r[0]["ladder"]) == ("sonnet", ["opus"])


def test_unknown_tag_full_ladder(tmp_path):
    t = tid()
    r = route(proj(tmp_path), [{"id": t}], {t: step("inline")}, str(tmp_path / "n.db"))
    assert (r[0]["model"], r[0]["ladder"]) == ("haiku", ["sonnet", "opus"])


def _seeded(tmp_path, cfg):
    db = str(tmp_path / "h.db")
    seed(db, "S-sonnet", "haiku", 10, 9, 0.01)
    seed(db, "S-sonnet", "sonnet", 10, 9, 0.5)
    seed(db, "S-sonnet", "opus", 10, 9, 2.0)
    t = tid()
    return route(proj(tmp_path, cfg), [{"id": t, "kind": "S-sonnet"}], {t: step("sonnet")}, db)


def test_floor_any_learned_order_puts_cheap_first(tmp_path):
    r = _seeded(tmp_path, {"ladder": ["opus", "sonnet", "haiku"], "ladder_floor": "any"})
    assert r[0]["model"] == "haiku"
    assert r[0]["ladder"] == ["sonnet", "opus"]


def test_floor_respected_with_stats(tmp_path):
    r = _seeded(tmp_path, None)
    assert "haiku" not in [r[0]["model"], *r[0]["ladder"]]
