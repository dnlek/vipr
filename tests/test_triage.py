from orchestrator import reviewer, triage

PERSP = [{"name": n} for n in ("security", "generic", "design")]
CFG = {"review": {"triage_model": "tiny"}}


def _setup(monkeypatch, triage_result):
    calls, tri = [], []
    monkeypatch.setattr(reviewer, "classify_diff", lambda d: list(PERSP))
    monkeypatch.setattr(
        reviewer, "run_review", lambda d, t, p, c, cfg, **kw: calls.append((p["name"], kw)) or {}
    )

    def fake(diff, cfg):
        tri.append(1)
        return triage_result

    monkeypatch.setattr(reviewer, "triage_diff", fake)
    return calls, tri


def test_empty_triage_skips_generic_design(monkeypatch):
    calls, _ = _setup(monkeypatch, "")
    reviewer.run_all_reviews("d", {}, 1, CFG)
    assert [n for n, _ in calls] == ["security"]


def test_findings_keep_all_and_pass_context(monkeypatch):
    calls, _ = _setup(monkeypatch, "- a.py:1-2 [high] x")
    reviewer.run_all_reviews("d", {}, 1, CFG)
    assert sorted(n for n, _ in calls) == ["design", "generic", "security"]
    assert all(kw["triage"] == "- a.py:1-2 [high] x" for _, kw in calls)


def test_off_does_not_skip(monkeypatch):
    calls, _ = _setup(monkeypatch, None)
    reviewer.run_all_reviews("d", {}, 1, {})
    assert len(calls) == 3
    assert all("triage" not in kw for _, kw in calls)


def test_unset_model_never_calls_llm(monkeypatch):
    monkeypatch.setattr(triage, "ollama_chat_json", lambda *a, **k: 1 / 0)
    assert triage.triage_diff("d", {}) is None
    assert triage.triage_diff("d", {"review": {"triage_model": ""}}) is None


def test_parse_and_error(monkeypatch):
    res = {"findings": [{"file": "a.py", "lines": "3-4", "severity": "high", "note": "n"}]}
    monkeypatch.setattr(triage, "ollama_chat_json", lambda *a, **k: res)
    assert triage.triage_diff("d", CFG) == "- a.py:3-4 [high] n"
    monkeypatch.setattr(triage, "ollama_chat_json", lambda *a, **k: {"findings": []})
    assert triage.triage_diff("d", CFG) == ""
    monkeypatch.setattr(triage, "ollama_chat_json", lambda *a, **k: 1 / 0)
    assert triage.triage_diff("d", CFG) is None
