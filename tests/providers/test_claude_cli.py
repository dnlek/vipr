import json
import stat

import pytest

from orchestrator.providers import claude_cli, resolve_provider_module

OK = {
    "type": "result",
    "is_error": False,
    "result": "hello back",
    "total_cost_usd": 0.0123,
    "usage": {"input_tokens": 11, "output_tokens": 7},
}


def fake_claude(tmp_path, monkeypatch, payload=OK, rc=0, err=""):
    """Fake `claude` on PATH: records argv + stdin, prints payload."""
    (tmp_path / "out.json").write_text(json.dumps(payload))
    (tmp_path / "err.txt").write_text(err)
    exe = tmp_path / "claude"
    exe.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/argv"\ncat > "{tmp_path}/stdin"\n'
        f'cat "{tmp_path}/out.json"\ncat "{tmp_path}/err.txt" >&2\nexit {rc}\n'
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    return tmp_path


def chat(**kw):
    msgs = kw.pop("messages", [{"role": "user", "content": "hi"}])
    return claude_cli.chat(msgs, temperature=0.2, max_tokens=100, model=kw.pop("model", None), **kw)


def test_parses_text_tokens_cost(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    r = chat()
    got = (r.text, r.prompt_tokens, r.completion_tokens, r.cost_usd)
    assert got == ("hello back", 11, 7, 0.0123)


def test_default_model_haiku_and_json_output(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    chat()
    argv = (tmp_path / "argv").read_text().split("\n")
    assert argv[argv.index("--model") + 1] == "haiku"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert "-p" in argv


def test_explicit_model(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    chat(model="sonnet")
    assert "sonnet" in (tmp_path / "argv").read_text().split("\n")


def test_system_and_turns(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    chat(messages=[
        {"role": "system", "content": "be terse"},
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q2"},
    ])
    argv = (tmp_path / "argv").read_text().split("\n")
    assert argv[argv.index("--system-prompt") + 1] == "be terse"
    assert (tmp_path / "stdin").read_text() == "User: q1\n\nAssistant: a1\n\nUser: q2"


def test_nonzero_exit_raises_with_stderr(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch, rc=1, err="boom")
    with pytest.raises(RuntimeError, match="boom"):
        chat()


def test_is_error_raises(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch, payload={**OK, "is_error": True, "result": "rate limited"})
    with pytest.raises(RuntimeError, match="rate limited"):
        chat()


def test_images_rejected(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="image"):
        chat(messages=[{"role": "user", "content": "x", "images": ["data:image/png;base64,AA"]}])


def test_check(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert claude_cli.check() is False
    fake_claude(tmp_path, monkeypatch)
    assert claude_cli.check() is True


@pytest.mark.parametrize("name", ["claude-cli", "claude_cli", "claude-code"])
def test_registered(name):
    assert resolve_provider_module(name) is claude_cli


def test_claude_still_anthropic():
    assert resolve_provider_module("claude").__name__.endswith("anthropic")
