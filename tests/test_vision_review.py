from orchestrator import reviewer, vision_review
from orchestrator.providers import gpt, ollama

B64 = "AAAA"
SHOT = {"url": f"data:image/png;base64,{B64}"}
TASK = {"id": 1, "title": "Fix button", "description": "button is broken"}
PERSP = {"name": "ux", "role": "UX", "focus": "ui"}


def _stub_chat(monkeypatch, reply):
    seen = {}

    def fake(messages, **kw):
        seen["msgs"], seen["kw"] = messages, kw
        return reply

    monkeypatch.setattr(vision_review, "ollama_chat", fake)
    return seen


def test_broken_reply_parsed_and_images_attached(monkeypatch):
    seen = _stub_chat(
        monkeypatch,
        'ok {"fixed": false, "regressions": ["header gone"], "summary": "button still broken"}',
    )
    v = vision_review.vision_verdict("button broken", [SHOT], [SHOT, SHOT])
    assert v == {"fixed": False, "regressions": ["header gone"], "summary": "button still broken"}
    assert seen["kw"]["role"] == "vision"
    imgs = [i for m in seen["msgs"] for i in m.get("images", [])]
    assert len(imgs) == 3 and all(i.startswith("data:image/png;base64,") for i in imgs)


def test_unparseable_reply_is_none(monkeypatch):
    _stub_chat(monkeypatch, "I cannot tell")
    assert vision_review.vision_verdict("x", [], [SHOT])["fixed"] is None


def test_no_after_images_skips_call(monkeypatch):
    seen = _stub_chat(monkeypatch, "{}")
    assert vision_review.vision_verdict("x", [], [])["fixed"] is None
    assert "msgs" not in seen


def test_ollama_provider_strips_data_uri():
    out = ollama._with_raw_images([{"role": "user", "content": "c", "images": [SHOT["url"]]}])
    assert out[0]["images"] == [B64]


def test_gpt_provider_emits_image_url_parts():
    out = gpt._normalize_messages([{"role": "user", "content": "c", "images": [SHOT["url"]]}])
    assert out[0]["content"] == [
        {"type": "text", "text": "c"},
        {"type": "image_url", "image_url": {"url": SHOT["url"]}},
    ]


def _run(monkeypatch, vision_reply, score=9, enabled=True):
    monkeypatch.setattr(
        reviewer, "ollama_chat",
        lambda m, **kw: f'{{"score": {score}, "verdict": "approve", "action_items": []}}',
    )
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer, "run_playwright_screenshots", lambda *a: [SHOT])
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    monkeypatch.setattr(reviewer, "vision_verdict", lambda *a, **k: vision_reply)
    cfg = {"review": {"vision": True}} if enabled else {}
    return reviewer.run_review("d", TASK, PERSP, 1, cfg)


def test_not_fixed_caps_score_and_adds_action_item(monkeypatch):
    r = _run(monkeypatch, {"fixed": False, "regressions": [], "summary": "still broken"})
    assert r["score"] == 5
    assert any("still broken" in str(a) for a in r["action_items"])
    assert r["vision_verdict"]["fixed"] is False


def test_fixed_no_cap(monkeypatch):
    r = _run(monkeypatch, {"fixed": True, "regressions": [], "summary": "ok"})
    assert r["score"] == 9 and r["action_items"] == []


def test_disabled_by_default(monkeypatch):
    r = _run(monkeypatch, {"fixed": False, "regressions": [], "summary": "x"}, enabled=False)
    assert r["score"] == 9 and "vision_verdict" not in r
