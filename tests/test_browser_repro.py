import json

from orchestrator import browser_repro
from orchestrator.browser_repro import repro_ui_bug

PNG = b"\x89PNG\r\n\x1a\nfake"


class FakePage:
    def __init__(self):
        self.calls = []

    def screenshot(self, **kw):
        return PNG

    def click(self, selector, **kw):
        self.calls.append(("click", selector))

    def fill(self, selector, text, **kw):
        self.calls.append(("fill", selector, text))

    def goto(self, url, **kw):
        self.calls.append(("goto", url))


def scripted_chat(replies):
    seen = []

    def chat(messages, **kw):
        seen.append((messages, kw))
        return replies[min(len(seen) - 1, len(replies) - 1)]

    chat.seen = seen
    return chat


def test_click_then_done_reproduced():
    chat = scripted_chat([
        json.dumps({"action": "click", "selector": "#save"}),
        json.dumps({"action": "done", "reproduced": True, "evidence": "Save button does nothing"}),
    ])
    page = FakePage()
    out = repro_ui_bug("Save button broken", page, chat=chat)
    assert out["reproduced"] is True
    assert out["evidence"] == "Save button does nothing"
    assert page.calls == [("click", "#save")]
    assert [s["action"] for s in out["steps"]] == ["click", "done"]
    assert out["screenshot"].startswith("data:image/png;base64,")
    msgs, kw = chat.seen[0]
    assert kw.get("role") == "vision"
    assert msgs[-1]["images"][0].startswith("data:image/png;base64,")


def test_endless_clicks_hit_max_steps():
    chat = scripted_chat([json.dumps({"action": "click", "selector": "a"})])
    page = FakePage()
    out = repro_ui_bug("x", page, chat=chat, max_steps=3)
    assert out["reproduced"] is None
    assert len(page.calls) == 3


def test_bad_json_twice_stops():
    chat = scripted_chat(["not json", "still not json"])
    out = repro_ui_bug("x", FakePage(), chat=chat, max_steps=8)
    assert out["reproduced"] is None
    assert len(chat.seen) == 2
    last = chat.seen[1][0][-1]["content"]
    assert "not json" in last or "invalid" in last.lower()


def test_hook_appends_repro_to_description(monkeypatch):
    from orchestrator import __main__ as main
    from orchestrator import config

    monkeypatch.setattr(config, "REVIEW_TOML", {
        "review": {"browser_repro": True},
        "reviewers": [{"name": "ui", "playwright": {"base_url": "http://x"}}],
    })
    got = {}

    def fake_run(issue, pw):
        got["pw"] = pw
        steps = [{"action": "done"}]
        return {"reproduced": True, "evidence": "broken", "steps": steps, "screenshot": ""}

    monkeypatch.setattr(browser_repro, "run_browser_repro", fake_run)
    task = {"title": "T", "description": "desc"}
    main._maybe_browser_repro(task)
    assert got["pw"] == {"base_url": "http://x"}
    assert task["description"].startswith("desc\n\nBrowser repro: True — broken; steps: ")


def test_hook_off_by_default(monkeypatch):
    from orchestrator import __main__ as main
    from orchestrator import config

    monkeypatch.setattr(config, "REVIEW_TOML", {"reviewers": [{"playwright": {}}]})
    task = {"title": "T", "description": "desc"}
    main._maybe_browser_repro(task)
    assert task["description"] == "desc"
