import io
import json
import types

import pytest

from orchestrator.harness.job import Job, JobError, parse_job, run_job
from vipr.cli import main

BASE = {
    "v": 1,
    "op": "chat",
    "kind": "summary",
    "task_id": "t1",
    "prompt": "hi",
    "choices": [{"model": "m/x"}],
}


def test_parse_round_trip():
    price = {"prompt": 1, "completion": 2}
    job = parse_job({**BASE, "attempt": 2, "system": "s", "max_price": price})
    assert isinstance(job, Job)
    got = (job.op, job.attempt, job.system, job.learn, job.knowledge)
    assert got == ("chat", 2, "s", True, None)
    assert job.choices == [{"model": "m/x"}]
    assert job.max_price == {"prompt": 1, "completion": 2}


@pytest.mark.parametrize(
    "mut",
    [
        {"v": 2},
        {"op": "nope"},
        {"task_id": None},
        {"prompt": None},
        {"choices": []},
    ],
)
def test_parse_errors(mut):
    d = {**BASE, **mut}
    d = {k: v for k, v in d.items() if v is not None}
    with pytest.raises(JobError):
        parse_job(d)


def test_parse_non_object():
    with pytest.raises(JobError):
        parse_job([1])


def _stub(monkeypatch, fail=False):
    def chat(messages, *, temperature, max_tokens, model, think):
        if fail:
            raise RuntimeError("boom")
        return types.SimpleNamespace(
            text="hello", prompt_tokens=5, completion_tokens=3, cost_usd=0.0012, cached_tokens=1
        )

    mod = types.SimpleNamespace(chat=chat, __name__="stub")
    monkeypatch.setattr("orchestrator.llm.resolve_provider_module", lambda p=None: mod)


def test_run_job_chat(monkeypatch):
    _stub(monkeypatch)
    res = run_job(parse_job(BASE))
    assert res.ok and res.text == "hello"
    (c,) = res.calls
    got = (c["model"], c["provider"], c["tokens_in"], c["tokens_out"])
    assert got == ("m/x", "openrouter", 5, 3)
    assert c["cost_usd"] == 0.0012 and c["cached"] == 1 and c["outcome"] == "ok"


def test_run_job_provider_error(monkeypatch):
    _stub(monkeypatch, fail=True)
    res = run_job(parse_job(BASE))
    assert not res.ok and res.error["code"] == "provider_error"
    assert res.calls[0]["outcome"] == "error"


def test_run_job_unsupported_op():
    res = run_job(parse_job({**BASE, "op": "embed"}))
    assert not res.ok and res.error["code"] == "unsupported_op"


def test_complete_cli(monkeypatch, capsys):
    _stub(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(BASE)))
    main(["complete"])
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["text"] == "hello"


@pytest.mark.parametrize("raw", ['{"v": 9}', "not json"])
def test_complete_cli_bad_job(monkeypatch, capsys, raw):
    monkeypatch.setattr("sys.stdin", io.StringIO(raw))
    main(["complete"])
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["error"]["code"] == "bad_job"
