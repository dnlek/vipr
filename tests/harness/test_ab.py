from orchestrator import config
from orchestrator.harness import job as jobmod
from orchestrator.harness.job import Job, _arms


def _job(tid, **kw):
    return Job(v=1, op="chat", kind="k", task_id=tid, prompt="p", choices=[{"model": "m"}], **kw)


def test_same_task_same_arm_and_split(monkeypatch):
    monkeypatch.setattr(config, "harness_ab", lambda: {"knowledge": 0.5, "route": 0.5})
    seen = {tuple(sorted(_arms(_job(f"t{i}")).items())) for i in range(60)}
    assert len(seen) == 4  # features split independently
    assert _arms(_job("x", attempt=1)) == _arms(_job("x", attempt=2))


def test_job_arm_overrides(monkeypatch):
    monkeypatch.setattr(config, "harness_ab", lambda: {"knowledge": 0.5})
    assert _arms(_job("x", arm="knowledge=b"))["knowledge"] == "b"


def test_b_arm_skips_knowledge_and_records_arm(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "harness_ab", lambda: {})
    called = []
    monkeypatch.setattr(jobmod, "_knowledge", lambda j, d: called.append(1) or ("K", [], [], []))
    sent = []

    def chat(messages, **kw):
        sent.append(messages)
        return "ok"

    monkeypatch.setattr(jobmod, "ollama_chat", chat, raising=False)
    import orchestrator.llm as llm

    monkeypatch.setattr(llm, "ollama_chat", chat)
    db = str(tmp_path / "s.db")
    for arm in ("knowledge=b", "knowledge=a"):
        j = _job("x", arm=arm, knowledge={"k": 1})
        jobmod.run_job(j, db)
        assert j.arm == arm
    assert len(called) == 1
    assert all(m["role"] != "system" for m in sent[0])
    assert any(m["role"] == "system" for m in sent[1])
