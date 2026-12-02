from pathlib import Path

from orchestrator import config, reviewer, vipr_state

CFG = {"review": {"precedents": True}}


def _embed(text: str) -> list[float]:
    t = text.lower()
    return [float("sql" in t), float("css" in t), 0.1]


def _setup(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(vipr_state, "_ollama_embed_text", _embed)
    monkeypatch.setattr(config, "WORK_DIR", tmp_path)


def test_stored_finding_returned_for_similar_diff(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    vipr_state.store_findings(tmp_path, "security", ["raw sql string concat", "css overflow bug"])
    block = reviewer.precedents_block(CFG, "+ cur.execute('select ' + sql_text)")
    assert "Historical precedents" in block
    assert block.index("raw sql") < block.index("css overflow")


def test_empty_store_no_block(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    assert reviewer.precedents_block(CFG, "+ sql") == ""


def test_off_by_default(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    vipr_state.store_findings(tmp_path, "security", ["raw sql"])
    assert reviewer.precedents_block({}, "+ sql") == ""
    assert reviewer.precedents_block({"review": {"precedents": False}}, "+ sql") == ""
