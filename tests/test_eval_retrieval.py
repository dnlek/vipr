import subprocess

from orchestrator import config, eval_retrieval, llm, reviewer


def _fake_review(seen):
    def run_review(diff, task, perspective, cycle, cfg):
        seen.append(reviewer.doc_retrieve("q"))
        return {"score": 7}

    return run_review


def test_run_eval_two_modes_and_table(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(reviewer, "run_review", _fake_review(seen))
    monkeypatch.setattr(config, "PROJECT_CONTEXT", "word " * 200)
    monkeypatch.setattr(llm, "doc_retrieve", lambda q: "short")
    cases = [{"id": "abc", "title": "t", "diff": "d"}]
    rows = eval_retrieval.run_eval(cases, [{"name": "a"}], {})
    assert len(seen) == 2
    r = rows[0]
    assert r["full_score"] == r["ret_score"] == 7
    assert r["full_tokens"] > r["ret_tokens"] > 0
    table = eval_retrieval.format_table(rows)
    assert "| abc t |" in table and "**average**" in table


def test_cases_from_git(tmp_path):
    def g(*a):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=x", "-c", "user.email=x@x",
                        *a], check=True, capture_output=True)

    g("init")
    for i in (1, 2):
        (tmp_path / f"f{i}").write_text(f"v{i}\n")
        g("add", ".")
        g("commit", "-m", f"commit {i}")
    cases = eval_retrieval.cases_from_git(str(tmp_path), 5)
    assert [c["title"] for c in cases] == ["commit 2", "commit 1"]
    assert all("diff --git" in c["diff"] for c in cases)
