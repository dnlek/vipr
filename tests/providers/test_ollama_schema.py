import types

from orchestrator import llm
from orchestrator.providers import ollama

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}}


def _post_spy(monkeypatch):
    sent = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "{}"}, "prompt_eval_count": 1, "eval_count": 1}

    def fake_post(url, json=None, timeout=None):
        sent.update(json)
        return Resp()

    monkeypatch.setattr(ollama.requests, "post", fake_post)
    return sent


def test_format_in_payload_when_given(monkeypatch):
    sent = _post_spy(monkeypatch)
    ollama.chat([{"role": "user", "content": "x"}], temperature=0, max_tokens=10, model="m",
                format=SCHEMA)
    assert sent["format"] == SCHEMA


def test_no_format_by_default(monkeypatch):
    sent = _post_spy(monkeypatch)
    ollama.chat([{"role": "user", "content": "x"}], temperature=0, max_tokens=10, model="m")
    assert "format" not in sent


def _fake_mod(supports):
    seen = {}
    mod = types.SimpleNamespace(__name__="fake")

    def chat(messages, **kw):
        seen.update(kw)
        return types.SimpleNamespace(text="{}", prompt_tokens=0, completion_tokens=0)

    mod.chat = chat
    if supports:
        mod.SUPPORTS_SCHEMA = True
    return mod, seen


def _run(monkeypatch, mod):
    monkeypatch.setattr(llm, "resolve_provider_module", lambda pid: mod)
    llm.ollama_chat([{"role": "user", "content": "x"}], schema=SCHEMA)


def test_schema_forwarded_when_supported(monkeypatch):
    mod, seen = _fake_mod(True)
    _run(monkeypatch, mod)
    assert seen["format"] == SCHEMA


def test_schema_dropped_without_flag(monkeypatch):
    mod, seen = _fake_mod(False)
    _run(monkeypatch, mod)
    assert "format" not in seen


def test_chat_json_passes_schema_to_both_calls(monkeypatch):
    calls = []

    def fake(messages, *a, **kw):
        calls.append(kw.get("schema"))
        return "not json" if len(calls) == 1 else "{}"

    monkeypatch.setattr(llm, "ollama_chat", fake)
    llm.ollama_chat_json([{"role": "user", "content": "x"}], schema=SCHEMA)
    assert calls == [SCHEMA, SCHEMA]
