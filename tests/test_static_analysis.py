from orchestrator import reviewer, static_analysis

DIFF = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"
CFG = {"review": {"static": ["ruff"]}}


def test_stub_output_in_block(monkeypatch):
    monkeypatch.setattr(static_analysis.shutil, "which", lambda b: "/bin/" + b)
    seen = {}

    def fake(specs, *a, **k):
        seen["cmd"] = specs[0]["command"]
        return [{"name": "ruff", "stdout": "x.py:1:1: E999 STUBBED"}]

    monkeypatch.setattr(static_analysis, "run_tools", fake)
    out = static_analysis.static_block(CFG, DIFF)
    assert "focus on what it cannot detect" in out and "STUBBED" in out
    assert "x.py" in seen["cmd"]


def test_missing_binary_no_error(monkeypatch):
    monkeypatch.setattr(static_analysis.shutil, "which", lambda b: None)
    assert static_analysis.static_block(CFG, DIFF) == ""


def test_unset_or_empty_is_noop():
    assert static_analysis.static_block({}, DIFF) == ""
    assert static_analysis.static_block({"review": {"static": []}}, DIFF) == ""


def test_in_review_prompt(monkeypatch):
    seen = {}
    monkeypatch.setattr(reviewer, "static_block", lambda cfg, diff: "\n\nSTATIC-X")
    monkeypatch.setattr(reviewer, "ollama_chat", lambda m, **k: seen.update(m=m) or
                        '{"score": 9, "verdict": "approve", "action_items": []}')
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer, "run_playwright_screenshots", lambda *a: [])
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    p = {"name": "a", "role": "r", "focus": "f"}
    reviewer.run_review(DIFF, {"id": "1", "title": "t"}, p, 1, CFG)
    assert "STATIC-X" in seen["m"][1]["content"]
