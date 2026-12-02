from orchestrator import index


class Fake:
    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, texts):
        self.calls.append(list(texts))
        return [[float(len(t)), 1.0, 0.5] for t in texts]

    @property
    def embedded(self):
        return [t for c in self.calls for t in c]


def _repo(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    (tmp_path / "b.md").write_text("# Title\n\nhello world\n")
    return tmp_path


def test_build_rows_match_chunks_and_roundtrip(tmp_path):
    root = _repo(tmp_path)
    fake = Fake()
    res = index.build_index(root, embed=fake)
    rows = index.load_vectors(root)
    assert res["chunks"] == len(rows) > 0
    assert {r["path"] for r in rows} == {"a.py", "b.md"}
    r = rows[0]
    assert r["vector"] == [float(len(r["text"])), 1.0, 0.5]


def test_rebuild_unchanged_no_embed_calls(tmp_path):
    root = _repo(tmp_path)
    index.build_index(root, embed=Fake())
    fake = Fake()
    index.build_index(root, embed=fake)
    assert fake.calls == []


def test_edit_embeds_only_changed_and_removes_stale(tmp_path):
    root = _repo(tmp_path)
    index.build_index(root, embed=Fake())
    (root / "b.md").write_text("# Title\n\nchanged body\n")
    fake = Fake()
    index.build_index(root, embed=fake)
    assert fake.embedded and all("changed body" in t for t in fake.embedded)
    texts = [r["text"] for r in index.load_vectors(root)]
    assert not any("hello world" in t for t in texts)
    (root / "b.md").unlink()
    fake = Fake()
    index.build_index(root, embed=fake)
    assert fake.calls == []
    assert {r["path"] for r in index.load_vectors(root)} == {"a.py"}
