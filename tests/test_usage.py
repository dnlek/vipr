from types import SimpleNamespace

import pytest

from orchestrator import llm, usage


@pytest.fixture(autouse=True)
def _clean():
    usage.reset()
    yield
    usage.set_sink(None)
    usage.reset()


def _stub(monkeypatch, chat):
    mod = SimpleNamespace(chat=chat)
    monkeypatch.setattr(llm, "resolve_provider_module", lambda *_a, **_k: mod)


def test_success_emits_event_and_totals_cost(monkeypatch):
    def chat(messages, **kw):
        return SimpleNamespace(text="x", prompt_tokens=10, completion_tokens=5, cost_usd=0.01)

    _stub(monkeypatch, chat)
    events = []
    usage.set_sink(events.append)
    assert llm.ollama_chat([{"role": "user", "content": "hi"}], tag="t") == "x"
    assert len(events) == 1
    ev = events[0]
    assert ev.outcome == "ok"
    assert ev.cost_usd == 0.01
    assert (ev.prompt_tokens, ev.completion_tokens) == (10, 5)
    assert ev.tag == "t"
    assert usage.total_cost_usd() == 0.01


def test_error_emits_event_and_reraises(monkeypatch):
    def chat(messages, **kw):
        raise RuntimeError("boom")

    _stub(monkeypatch, chat)
    events = []
    usage.set_sink(events.append)
    with pytest.raises(RuntimeError, match="boom"):
        llm.ollama_chat([{"role": "user", "content": "hi"}])
    assert [e.outcome for e in events] == ["error"]


def test_no_sink_is_noop(monkeypatch):
    _stub(
        monkeypatch,
        lambda m, **kw: SimpleNamespace(text="x", prompt_tokens=1, completion_tokens=1),
    )
    assert llm.ollama_chat([{"role": "user", "content": "hi"}]) == "x"
    assert usage.total_cost_usd() == 0.0


def _cost_chat(messages, **kw):
    return SimpleNamespace(text="x", prompt_tokens=1, completion_tokens=1, cost_usd=0.01)


def test_cap_raises_on_third_call_without_sink(monkeypatch):
    _stub(monkeypatch, _cost_chat)
    usage.set_cap(0.02)
    try:
        msgs = [{"role": "user", "content": "hi"}]
        llm.ollama_chat(msgs)
        llm.ollama_chat(msgs)
        with pytest.raises(usage.BudgetExceeded):
            llm.ollama_chat(msgs)
    finally:
        usage.set_cap(None)


def test_no_cap_never_raises(monkeypatch):
    _stub(monkeypatch, _cost_chat)
    for _ in range(5):
        llm.ollama_chat([{"role": "user", "content": "hi"}])
    assert usage.total_cost_usd() == pytest.approx(0.05)


def test_reset_clears_cap(monkeypatch):
    usage.set_cap(0.0)
    usage.reset()
    _stub(monkeypatch, _cost_chat)
    llm.ollama_chat([{"role": "user", "content": "hi"}])
