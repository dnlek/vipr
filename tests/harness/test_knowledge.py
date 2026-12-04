

from orchestrator.harness import knowledge
from orchestrator.harness.job import parse_job, run_job
from vipr.cli import main

DOCS = ["alpha beta gamma", "zyxwv quokka rare", "alpha delta epsilon"]


def fake_embed(texts):
    return [[1.0, 0.0] if "alpha" in t else [0.0, 1.0] for t in texts]


def test_rare_term_ranks_first_and_candidate_hidden():
    knowledge.add("summary", "doc", DOCS, "f.md", fake_embed)
    knowledge.add("summary", "doc", ["quokka quokka secret"], None, fake_embed, status="candidate")
    knowledge.add("other", "doc", ["quokka elsewhere"], None, fake_embed)
    hits, _ = knowledge.search("summary", "quokka", 5, 500, embed=fake_embed)
    assert hits[0]["text"] == "zyxwv quokka rare"
    assert all("secret" not in h["text"] and "elsewhere" not in h["text"] for h in hits)


def test_max_tokens_cuts_block():
    knowledge.add("k", "rule", ["one two three four five"] * 5, status="active")
    assert len(knowledge.search("k", "one", 5, 100)[0]) == 5
    assert len(knowledge.search("k", "one", 5, 12)[0]) == 2
    assert knowledge.search("k", "one", 5, 1)[0] == []


def test_split_file(tmp_path):
    md = tmp_path / "a.md"
    md.write_text("intro\n## A\nx\n## B\ny\n")
    assert knowledge.split_file(md) == ["intro", "## A\nx", "## B\ny"]
    jl = tmp_path / "a.jsonl"
    jl.write_text('{"text": "one"}\n\n{"q": 1}\n')
    assert knowledge.split_file(jl) == ["one", '{"q": 1}']


def test_run_job_injects_block_ids_and_uses(monkeypatch):
    ids = knowledge.add("summary", "doc", DOCS, None, fake_embed)
    monkeypatch.setattr("orchestrator.index.default_embedder", lambda: fake_embed)
    seen = {}

    def fake_chat(messages, **kw):
        seen["system"] = messages[0]["content"]
        return "out"

    monkeypatch.setattr("orchestrator.llm.ollama_chat", fake_chat)
    job = parse_job(
        {
            "v": 1, "op": "chat", "kind": "summary", "task_id": "t", "prompt": "quokka",
            "system": "SYS", "choices": [{"model": "m/x"}],
            "knowledge": {"k": 1, "max_tokens": 100},
        }
    )  # fmt: skip
    res = run_job(job)
    assert res.text == "out"
    assert seen["system"].startswith("Known for this task:\n- zyxwv quokka rare")
    assert seen["system"].endswith("SYS")
    assert res.knowledge_ids == [ids[1]]
    assert any(c.get("embed") for c in res.calls)
    uses = {r["id"]: r["uses"] for r in knowledge.ls("summary")}
    assert uses == {ids[0]: 0, ids[1]: 1, ids[2]: 0}


def test_cli_add_ls(tmp_path, monkeypatch, capsys):
    f = tmp_path / "d.md"
    f.write_text("## A\nfoo\n## B\nbar\n")
    monkeypatch.setattr("orchestrator.index.default_embedder", lambda: fake_embed)
    main(["knowledge", "add", "--kind", "k", "--type", "doc", str(f)])
    main(["knowledge", "ls", "--kind", "k"])
    out = capsys.readouterr().out
    assert "added 2 doc item(s) to k" in out
    assert out.count("  k  doc  active") == 2
