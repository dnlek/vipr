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
