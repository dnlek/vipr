import sqlite3
import time

import pytest

from orchestrator.harness import prices, store
from orchestrator.harness.job import parse_job, run_job

MODELS = {
    "data": [
        {"id": "m/x", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
        {"id": "m/bad", "pricing": {"prompt": "-1"}},
    ]
}
JOB = {
    "v": 1, "op": "chat", "kind": "summary", "task_id": "t1", "prompt": "hello world",
    "choices": [{"model": "m/x"}], "max_tokens": 100,
}  # fmt: skip


class Resp:
    def __init__(self, body, fail=False):
        self.body, self.fail = body, fail

    def raise_for_status(self):
        if self.fail:
            raise RuntimeError("http 500")

    def json(self):
        return self.body


@pytest.fixture
def fetch(monkeypatch):
    state = {"n": 0, "fail": False}

    def get(url, timeout=None):
        state["n"] += 1
        return Resp(MODELS, state["fail"])

    monkeypatch.setattr(prices._SESSION, "get", get)
    return state


def _rows():
    conn = store._connect(store.resolve_path(None))
    return conn.execute("SELECT model, prompt, completion FROM prices").fetchall()


def test_refresh_fills_table_and_skips_when_fresh(fetch):
    prices.refresh()
    assert ("m/x", 1e-6, 2e-6) in _rows()
    prices.refresh()
    assert fetch["n"] == 1


def test_stale_table_with_failing_fetch_keeps_rows(fetch):
    prices.refresh()
    conn = store._connect(store.resolve_path(None))
    conn.execute("UPDATE prices SET fetched_at=?", (time.time() - 90000,))
    fetch["fail"] = True
    prices.refresh()
    assert fetch["n"] == 2
    assert ("m/x", 1e-6, 2e-6) in _rows()


def test_v1_db_upgrades_with_prices_table(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("PRAGMA user_version=1")
    c.close()
    assert store._connect(p).execute("SELECT count(*) FROM prices").fetchone() == (0,)


def test_estimate_without_history_uses_half_max_tokens(fetch):
    job = parse_job(JOB)
    got = prices.estimate(job, "openrouter:m/x")
    pt = got and (got - 50 * 2e-6) / 1e-6  # prompt tokens implied
    assert got is not None and 1 <= round(pt) <= 5


def test_estimate_uses_history_p50(fetch):
    job = parse_job(JOB)
    base = prices.estimate(job, "m/x")
    calls = [{"model": "m/x", "tokens_out": t, "outcome": "ok"} for t in (10, 20, 30)]
    calls.append({"model": "m/x", "tokens_out": 999, "outcome": "error"})
    store.record_calls(None, job, "j", calls)
    got = prices.estimate(job, "m/x")
    assert got == pytest.approx(base - 50 * 2e-6 + 20 * 2e-6)


def test_no_price_means_none(fetch):
    assert prices.estimate(parse_job(JOB), "m/unknown") is None


def test_op_estimate_calls_nothing(fetch, monkeypatch):
    monkeypatch.setattr("orchestrator.harness.job.uuid", None)  # would break any real call path
    choices = [{"model": "m/x"}, {"model": "m/y"}]
    res = run_job(parse_job({**JOB, "op": "estimate", "choices": choices}))
    assert res.ok and [c["model"] for c in res.calls] == ["m/x", "m/y"]
    assert res.calls[0]["estimate_usd"] > 0 and res.calls[1]["estimate_usd"] is None


def test_over_budget_refuses_without_calling(fetch, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("model called")

    monkeypatch.setattr("orchestrator.llm.ollama_chat", boom)
    res = run_job(parse_job({**JOB, "budget_usd": 1e-9}))
    assert not res.ok and res.error["code"] == "over_budget" and res.estimate_usd > 0
    assert res.calls == []


def test_chat_fills_estimate_per_call(fetch, monkeypatch):
    monkeypatch.setattr("orchestrator.llm.ollama_chat", lambda *a, **k: "ok")
    res = run_job(parse_job({**JOB, "budget_usd": 1.0}))
    assert res.ok and res.estimate_usd > 0
