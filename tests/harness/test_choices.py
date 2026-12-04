import types

import pytest
import requests

from orchestrator import usage
from orchestrator.harness.choices import passes_on, run_choices
from orchestrator.harness.job import parse_job

JOB = parse_job(
    {
        "v": 1,
        "op": "chat",
        "kind": "k",
        "task_id": "t",
        "prompt": "hi",
        "choices": [{"model": "a"}, {"model": "b"}],
    }
)


def http_error(status, body=""):
    resp = types.SimpleNamespace(status_code=status, text=body)
    return requests.HTTPError(f"{status}", response=resp)


def fake(*steps):
    """Each step is an exception to raise or text to return; records models called."""
    seen = []

    def call(choice):
        seen.append(choice["model"])
        step = steps[len(seen) - 1]
        if isinstance(step, Exception):
            raise step
        return step

    call.seen = seen
    return call


def test_503_then_ok():
    call = fake(http_error(503), "hello")
    r = run_choices(JOB, call)
    assert r.ok and r.text == "hello"
    assert call.seen == ["a", "b"]
    assert [c["outcome"] for c in r.calls] == ["error", "ok"]


def test_400_plain_stops():
    call = fake(http_error(400, "bad request"), "never")
    r = run_choices(JOB, call)
    assert not r.ok and r.error["code"] == "provider_error"
    assert call.seen == ["a"] and len(r.calls) == 1


def test_400_no_endpoints_passes_on():
    r = run_choices(JOB, fake(http_error(400, "No endpoints found"), "x"))
    assert r.ok


def test_empty_passes_on():
    r = run_choices(JOB, fake("  ", "text"))
    assert r.ok and [c["outcome"] for c in r.calls] == ["empty", "ok"]


def test_all_empty_fails():
    r = run_choices(JOB, fake("", ""))
    assert not r.ok and len(r.calls) == 2


def test_budget_exceeded_stops():
    call = fake(usage.BudgetExceeded("cap"), "x")
    r = run_choices(JOB, call)
    assert not r.ok and call.seen == ["a"]


def test_connection_error_passes_on():
    assert run_choices(JOB, fake(requests.ConnectionError("down"), "x")).ok


@pytest.mark.parametrize("status", [404, 408, 429, 500])
def test_passes_on_statuses(status):
    assert passes_on(http_error(status))


def test_no_status_stops():
    assert not passes_on(RuntimeError("no key"))
