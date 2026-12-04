from orchestrator import reviewer

PERSPECTIVES = [
    {"name": "a", "role": "A", "focus": "fa"},
    {"name": "b", "role": "B", "focus": "fb"},
    {"name": "c", "role": "C", "focus": "fc"},
]
TASK = {"id": 1, "title": "t"}


def _stub(monkeypatch):
    calls = []

    def fake(diff, task, perspective, cycle, cfg, review_plan=None):
        calls.append((perspective["name"], review_plan))
        return {"perspective": perspective["name"], "score": 8, "verdict": "approve"}

    monkeypatch.setattr(reviewer, "run_review", fake)
    monkeypatch.setattr(reviewer, "classify_diff", lambda diff: list(PERSPECTIVES))
    return calls


def test_none_plan_runs_all(monkeypatch):
    calls = _stub(monkeypatch)
    out = reviewer.run_all_reviews("d", TASK, 1, {})
    assert sorted(c[0] for c in calls) == ["a", "b", "c"]
    assert len(out) == 3
    assert all(c[1] is None for c in calls)


def test_plan_runs_only_planned(monkeypatch):
    calls = _stub(monkeypatch)
    plan = {"perspectives": ["a", "c"], "priority_files": ["x.py"], "focus_notes": {"a": "n"}}
    out = reviewer.run_all_reviews("d", TASK, 1, {}, review_plan=plan)
    assert sorted(c[0] for c in calls) == ["a", "c"]
    assert [r["perspective"] for r in out] == ["a", "c"]
    assert all(c[1] is plan for c in calls)


def test_plan_with_no_matching_perspective_falls_back_to_all(monkeypatch):
    calls = _stub(monkeypatch)
    plan = {"perspectives": ["zzz"], "priority_files": [], "focus_notes": ""}
    reviewer.run_all_reviews("d", TASK, 1, {}, review_plan=plan)
    assert len(calls) == 3


def test_run_review_applies_focus_note_and_priority_files(monkeypatch):
    seen = {}

    def fake_chat(messages, **kw):
        seen["msgs"] = messages
        return '{"score": 9, "verdict": "approve", "action_items": []}'

    monkeypatch.setattr(reviewer, "ollama_chat", fake_chat)
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    plan = {"perspectives": ["a"], "priority_files": ["x.py"], "focus_notes": {"a": "WATCHFOR"}}
    reviewer.run_review("d", TASK, PERSPECTIVES[0], 1, {}, review_plan=plan)
    assert "WATCHFOR" in seen["msgs"][0]["content"]
    assert "x.py" in seen["msgs"][1]["content"]

    reviewer.run_review("d", TASK, PERSPECTIVES[1], 1, {}, review_plan=plan)
    assert "WATCHFOR" not in seen["msgs"][0]["content"]


def _reviews_stub(monkeypatch, items_by_perspective):
    def fake(diff, task, perspective, cycle, cfg, review_plan=None):
        return {
            "perspective": perspective["name"], "score": 4, "verdict": "request_changes",
            "action_items": items_by_perspective[perspective["name"]],
        }

    monkeypatch.setattr(reviewer, "run_review", fake)
    monkeypatch.setattr(reviewer, "classify_diff", lambda diff: PERSPECTIVES[:2])


def test_synthesize_merges_duplicates(monkeypatch):
    same = [{"problem": "SQL injection in q()", "fix": "parametrize"}]
    _reviews_stub(monkeypatch, {"a": same, "b": same})
    seen = []

    def fake_json(messages, **kw):
        seen.append((messages[1]["content"], kw["temperature"]))
        return {"action_items": same, "tradeoffs": []}

    monkeypatch.setattr(reviewer, "ollama_chat_json", fake_json)
    out = reviewer.run_all_reviews("d", TASK, 1, {"review": {"synthesize": True}})
    assert seen[0][0].count("SQL injection") == 2 and seen[0][1] == 0.1
    assert out[0]["synthesis"]["action_items"] == same
    assert len(out) == 2


def test_synthesize_contradiction_becomes_tradeoff(monkeypatch):
    _reviews_stub(monkeypatch, {
        "a": [{"problem": "add cache", "fix": "x"}],
        "b": [{"problem": "remove cache", "fix": "y"}],
    })
    monkeypatch.setattr(
        reviewer, "ollama_chat_json",
        lambda m, **kw: {"action_items": [], "tradeoffs": ["add cache vs remove cache"]},
    )
    out = reviewer.run_all_reviews("d", TASK, 1, {"review": {"synthesize": True}})
    assert out[0]["synthesis"]["tradeoffs"] == ["add cache vs remove cache"]
    assert out[0]["synthesis"]["action_items"] == []


def test_synthesize_off_makes_no_call(monkeypatch):
    _reviews_stub(monkeypatch, {"a": [{"problem": "p"}], "b": [{"problem": "q"}]})

    def boom(*a, **k):
        raise AssertionError("synthesis called")

    monkeypatch.setattr(reviewer, "ollama_chat_json", boom)
    for cfg in ({}, {"review": {}}, {"review": {"synthesize": False}}):
        out = reviewer.run_all_reviews("d", TASK, 1, cfg)
        assert not any("synthesis" in r for r in out)


def test_synthesize_error_falls_back_to_raw(monkeypatch):
    _reviews_stub(monkeypatch, {"a": [{"problem": "p"}], "b": [{"problem": "q"}]})

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(reviewer, "ollama_chat_json", boom)
    out = reviewer.run_all_reviews("d", TASK, 1, {"review": {"synthesize": True}})
    assert not any("synthesis" in r for r in out)


def _review(monkeypatch, perspective, reply):
    seen = {}

    def fake_chat(messages, **kw):
        seen["system"] = messages[0]["content"]
        return reply

    monkeypatch.setattr(reviewer, "ollama_chat", fake_chat)
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    return reviewer.run_review("d", TASK, perspective, 1, {}), seen


def _votes(monkeypatch, replies, votes):
    calls = []

    def fake_chat(messages, **kw):
        calls.append(kw["temperature"])
        return replies[len(calls) - 1]

    monkeypatch.setattr(reviewer, "ollama_chat", fake_chat)
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    cfg = {"review": {"security_votes": votes}}
    sec = {"name": "security", "role": "R", "focus": "f"}
    return reviewer.run_review("d", TASK, sec, 1, cfg), calls


def _items(*items):
    import json

    return json.dumps({"score": 5, "verdict": "approve", "action_items": list(items)})


def test_security_votes_majority_kept(monkeypatch):
    replies = [_items("A", "B"), _items("a ", "C"), _items("D")]
    out, calls = _votes(monkeypatch, replies, 3)
    assert out["action_items"] == ["A"]
    assert calls == [0.7, 0.7, 0.7]


def test_security_votes_one_is_single_call(monkeypatch):
    out, calls = _votes(monkeypatch, [_items("A", "B")], 1)
    assert out["action_items"] == ["A", "B"]
    assert calls == [0.3]


def test_security_votes_ignored_for_other_perspectives(monkeypatch):
    calls = []
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    monkeypatch.setattr(reviewer, "ollama_chat", lambda m, **kw: calls.append(1) or _items("A"))
    reviewer.run_review("d", TASK, PERSPECTIVES[0], 1, {"review": {"security_votes": 3}})
    assert calls == [1]


def test_security_weights_security_highest():
    w = reviewer.SCORE_WEIGHTS["security"]
    assert max(w, key=w.get) == "security"


def test_rubric_total_is_weighted_sum(monkeypatch):
    reply = (
        '{"score": 7, "verdict": "approve", "action_items": [], '
        '"scores": {"correctness": 3, "security": 2, "maintainability": 1, "test_coverage": 0}}'
    )
    out, seen = _review(monkeypatch, {"name": "security", "role": "R", "focus": "f"}, reply)
    w = reviewer.SCORE_WEIGHTS["security"]
    expected = 3 * w["correctness"] + 2 * w["security"] + 1 * w["maintainability"]
    assert out["scores_total"] == expected
    assert out["score"] == 7
    assert "test_coverage" in seen["system"]


def test_missing_scores_no_total(monkeypatch):
    out, _ = _review(monkeypatch, PERSPECTIVES[0], '{"score": 9, "verdict": "approve"}')
    assert "scores_total" not in out
    out, _ = _review(monkeypatch, PERSPECTIVES[0], '{"score": 9, "scores": "bad"}')
    assert "scores_total" not in out


def _file_diff(name, n):
    return f"diff --git a/{name} b/{name}\n" + "\n".join(f"+l{i}" for i in range(n - 1)) + "\n"


def test_large_diff_chunks_per_file(monkeypatch):
    diffs, scores = [], {"f1.py": 9, "f2.py": 3, "f3.py": 8}

    def fake(diff, task, perspective, cycle, cfg, **kw):
        name = diff.split()[2][2:]
        diffs.append((perspective["name"], name))
        return {
            "perspective": perspective["name"], "score": scores[name],
            "verdict": "approve" if scores[name] > 5 else "reject",
            "action_items": [f"{perspective['name']}:{name}"],
        }

    monkeypatch.setattr(reviewer, "run_review", fake)
    monkeypatch.setattr(reviewer, "classify_diff", lambda d: list(PERSPECTIVES[:2]))
    diff = _file_diff("f1.py", 200) + _file_diff("f2.py", 200) + _file_diff("f3.py", 200)
    out = reviewer.run_all_reviews(diff, TASK, 1, {})
    assert len(diffs) == 6  # 3 chunks x 2 perspectives
    assert [r["perspective"] for r in out] == ["a", "b"]
    assert out[0]["score"] == 3 and out[0]["verdict"] == "reject"
    assert out[0]["action_items"] == ["a:f1.py", "a:f2.py", "a:f3.py"]


def test_small_diff_single_chunk(monkeypatch):
    calls = _stub(monkeypatch)
    reviewer.run_all_reviews(_file_diff("f1.py", 50) + _file_diff("f2.py", 50), TASK, 1, {})
    assert len(calls) == 3


def test_review_and_synthesize_pass_schema(monkeypatch):
    seen = []

    def fake_chat(messages, **kw):
        seen.append(kw.get("schema"))
        return '{"score": 9, "verdict": "approve", "action_items": []}'

    monkeypatch.setattr(reviewer, "ollama_chat", fake_chat)
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    reviewer.run_review("d", TASK, PERSPECTIVES[0], 1, {})
    assert seen == [reviewer.REVIEW_SCHEMA]

    sj = {}
    monkeypatch.setattr(reviewer, "ollama_chat_json", lambda m, **kw: sj.update(kw) or {})
    reviewer.synthesize_reviews([{"perspective": "a", "verdict": "request_changes",
                          "action_items": [{"problem": "p", "fix": "f"}]}])
    assert sj["schema"] is reviewer.SYNTH_SCHEMA
