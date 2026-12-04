import types

from orchestrator.harness.router import explores, order

A, B = {"model": "cheap"}, {"model": "strong"}


def job(task_id="t0", choices=None):
    return types.SimpleNamespace(kind="k", task_id=task_id, choices=choices or [A, B])


def row(model, calls, pass_rate):
    return {
        "kind": "k",
        "model": model,
        "calls": calls,
        "outcomes": calls,
        "wins": round(calls * pass_rate),
    }


def pick(stats, costs, choices=None):
    tid = next(f"t{i}" for i in range(1000) if not explores(f"t{i}"))
    return order(job(tid, choices), stats, costs)


def test_cheap_passes_80_stays_first():
    st = [row("cheap", 100, 0.8), row("strong", 100, 0.95)]
    got, routed = pick(st, {"cheap": 1, "strong": 3})
    assert got == [A, B] and routed


def test_cheap_passes_20_strong_first():
    st = [row("cheap", 100, 0.2), row("strong", 100, 0.95)]
    got, routed = pick(st, {"cheap": 1, "strong": 3})
    assert got == [B, A] and routed


def test_few_samples_keep_caller_order():
    got, routed = pick([row("cheap", 5, 0.0), row("strong", 100, 0.95)], {"cheap": 1, "strong": 3})
    assert got == [A, B] and not routed


def test_single_choice_and_missing_cost_untouched():
    st = [row("cheap", 100, 0.2), row("strong", 100, 0.95)]
    assert pick(st, {"cheap": 1, "strong": 3}, [A])[1] is False
    assert pick(st, {"cheap": 1}) == ([A, B], False)


def test_explore_bucket_stable_and_about_10pct():
    assert explores("x") == explores("x")
    share = sum(explores(f"task-{i}") for i in range(2000)) / 2000
    assert 0.07 < share < 0.13
    tid = next(f"t{i}" for i in range(1000) if explores(f"t{i}"))
    st = [row("cheap", 100, 0.2), row("strong", 100, 0.95)]
    assert order(job(tid), st, {"cheap": 1, "strong": 3}) == ([A, B], False)


def _run(monkeypatch, route):
    from orchestrator import config
    from orchestrator.harness import prices, stats
    from orchestrator.harness.job import parse_job, run_job

    seen = []

    def chat(messages, *, temperature, max_tokens, model, think):
        seen.append(model)
        return types.SimpleNamespace(
            text="hi", prompt_tokens=1, completion_tokens=1, cost_usd=0.0, cached_tokens=0
        )

    mod = types.SimpleNamespace(chat=chat, __name__="stub")
    monkeypatch.setattr("orchestrator.llm.resolve_provider_module", lambda p=None: mod)
    monkeypatch.setattr(config, "harness_route", lambda: route)
    price = {"cheap": 1, "strong": 3}
    monkeypatch.setattr(prices, "estimate", lambda j, m, db=None, k="": price[m])
    rows = [row("cheap", 100, 0.2), row("strong", 100, 0.95)]
    monkeypatch.setattr(stats, "stats", lambda db, **kw: rows)
    tid = next(f"t{i}" for i in range(1000) if not explores(f"t{i}"))
    d = {"v": 1, "op": "chat", "kind": "k", "task_id": tid, "prompt": "p", "choices": [A, B]}
    return run_job(parse_job(d)), seen


def test_job_route_off_keeps_order(monkeypatch):
    res, seen = _run(monkeypatch, False)
    assert seen == ["cheap"] and not res.routed


def test_job_route_on_reorders(monkeypatch):
    res, seen = _run(monkeypatch, True)
    assert seen == ["strong"] and res.routed is True
