from __future__ import annotations

import requests

from orchestrator.providers import openrouter, resolve_provider_module, resolve_provider_name


class _Resp:
    ok = True
    status_code = 200
    text = ""

    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


def test_chat_posts_usage_include_bearer_and_fills_cost(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    seen = {}

    def fake_post(self, url, **kw):
        seen["url"] = url
        seen.update(kw)
        return _Resp(
            {
                "choices": [{"message": {"content": " hi "}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 3,
                    "cost": 0.0012,
                    "prompt_tokens_details": {"cached_tokens": 50},
                },
            }
        )

    monkeypatch.setattr(requests.Session, "post", fake_post)
    res = openrouter.chat(
        [{"role": "user", "content": "x"}], temperature=0.1, max_tokens=5, model="m/x"
    )
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["json"]["usage"]["include"] is True
    assert seen["json"]["model"] == "m/x"
    assert seen["headers"]["Authorization"] == "Bearer sk-or-test"
    assert "HTTP-Referer" not in seen["headers"] and "X-Title" not in seen["headers"]
    assert (res.text, res.prompt_tokens, res.completion_tokens) == ("hi", 10, 3)
    assert res.cost_usd == 0.0012
    assert res.cached_tokens == 50


def test_resolve_openrouter():
    assert resolve_provider_name("openrouter") == "openrouter"
    assert resolve_provider_module("openrouter") is openrouter


def _capture(monkeypatch, reply):
    seen = {}

    def fake_post(self, url, **kw):
        seen["url"] = url
        seen.setdefault("calls", []).append(kw["json"])
        seen["json"] = kw["json"]
        return _Resp(reply(kw["json"]))

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(requests.Session, "post", fake_post)
    return seen


def test_chat_route_reasoning_off_and_reply_fields(monkeypatch):
    reply = {
        "provider": "DeepInfra",
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"completion_tokens_details": {"reasoning_tokens": 7}},
    }
    seen = _capture(monkeypatch, lambda j: reply)
    route = {
        "order": ["DeepInfra"],
        "allow_fallbacks": False,
        "max_price": {"prompt": 1, "completion": 2},
    }
    res = openrouter.chat(
        [{"role": "user", "content": "x"}],
        temperature=0,
        max_tokens=5,
        model="m/x",
        route=route,
    )
    body = seen["json"]
    assert body["provider"]["order"] == ["DeepInfra"]
    assert body["provider"]["allow_fallbacks"] is False
    assert body["provider"]["max_price"] == {"prompt": 1, "completion": 2}
    assert body["reasoning"] == {"enabled": False}
    assert (res.provider, res.reasoning_tokens) == ("DeepInfra", 7)


def test_chat_think_and_no_route(monkeypatch):
    seen = _capture(monkeypatch, lambda j: {"choices": [{"message": {"content": "ok"}}]})
    openrouter.chat(
        [{"role": "user", "content": "x"}], temperature=0, max_tokens=5, model="m/x", think=True
    )
    assert "reasoning" not in seen["json"] and "provider" not in seen["json"]


def test_chat_image_message_becomes_image_url_part(monkeypatch):
    seen = _capture(monkeypatch, lambda j: {"choices": [{"message": {"content": "ok"}}]})
    uri = "data:image/png;base64,AAA"
    openrouter.chat(
        [{"role": "user", "content": "see", "images": [uri]}],
        temperature=0,
        max_tokens=5,
        model="m/x",
    )
    content = seen["json"]["messages"][0]["content"]
    assert content == [
        {"type": "text", "text": "see"},
        {"type": "image_url", "image_url": {"url": uri}},
    ]


def test_embed_returns_vectors_batches_and_emits_cost(monkeypatch):
    def reply(j):
        n = len(j["input"])
        data = [{"index": i, "embedding": [float(len(j["input"][i]))]} for i in range(n)]
        return {"data": data[::-1], "usage": {"prompt_tokens": n, "cost": 0.001}}

    seen = _capture(monkeypatch, reply)
    events = []
    monkeypatch.setattr("orchestrator.usage.emit", events.append)
    texts = ["a" * (i + 1) for i in range(openrouter.EMBED_BATCH + 1)]
    vecs = openrouter.embed(texts, model="m/e")
    assert seen["url"] == "https://openrouter.ai/api/v1/embeddings"
    assert [len(c["input"]) for c in seen["calls"]] == [openrouter.EMBED_BATCH, 1]
    assert vecs == [[float(i + 1)] for i in range(len(texts))]
    (ev,) = events
    assert ev.model == "m/e" and ev.cost_usd == 0.002 and ev.prompt_tokens == len(texts)
