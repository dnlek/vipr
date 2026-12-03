from orchestrator import config, index, retrieve
from orchestrator.llm import doc_retrieve


def fake_embed(texts):
    return [[float(t.lower().count("zebra")), float(t.lower().count("hello")), 0.1] for t in texts]


def test_rrf_fuse_prefers_item_high_in_both():
    fused = retrieve.rrf_fuse([["a", "b", "c"], ["d", "b", "a"]])
    assert fused[0] in ("a", "b")
    assert fused.index("b") < fused.index("c")
    assert fused.index("b") < fused.index("d")
    assert set(fused) == {"a", "b", "c", "d"}


def test_bm25_ranks_rare_term_chunk_first():
    docs = ["the cat sat on the mat", "the dog and the cat", "quokka habitat notes", "the the the"]
    assert retrieve.bm25_rank("quokka", docs)[0] == 2
    assert 3 not in retrieve.bm25_rank("quokka", docs)  # no matching term -> not ranked


def test_cosine_rank_orders_by_similarity():
    assert retrieve.cosine_rank([1.0, 0.0], [[0.0, 1.0], [1.0, 0.1], [-1.0, 0.0]]) == [1, 0, 2]


def _repo(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 'hello'\n")
    (tmp_path / "zoo.md").write_text("# Zoo\n\nThe zebra lives here.\n")
    index.build_index(tmp_path, embed=fake_embed)
    return tmp_path


def test_hybrid_search_returns_path_line_headers(tmp_path):
    root = _repo(tmp_path)
    out = retrieve.hybrid_search(root, "zebra", top_k=1, embed=fake_embed)
    assert out.startswith("zoo.md:1")
    assert "zebra" in out
    assert "a.py" not in out


def test_hybrid_search_embed_failure_falls_back_to_bm25(tmp_path):
    root = _repo(tmp_path)

    def boom(_):
        raise RuntimeError("ollama down")

    assert retrieve.hybrid_search(root, "zebra", top_k=1, embed=boom).startswith("zoo.md:")


def test_doc_retrieve_without_index_returns_project_context(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "PROJECT_CONTEXT", "CTX")
    assert doc_retrieve("anything") == "CTX"


def test_doc_retrieve_uses_index(tmp_path, monkeypatch):
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "PROJECT_CONTEXT", "CTX")
    monkeypatch.setattr(index, "default_embedder", lambda: fake_embed)
    assert "zoo.md:" in doc_retrieve("zebra")
