import subprocess
import tomllib

import pytest

from orchestrator import config
from orchestrator.llm_roles import apply_llm_config_section
from vipr import init as vinit


class _R:
    def __init__(self, rc=0, out=""):
        self.returncode, self.stdout, self.stderr = rc, out, ""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for k in (
        "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
        "GOOGLE_AI_API_KEY", "OPENROUTER_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config, "LLM_API_KEYS", {})
    monkeypatch.setattr(vinit.shutil, "which", lambda n: None)
    monkeypatch.setattr(vinit.subprocess, "run", lambda *a, **k: _R(1))

    def down(*a, **k):
        raise OSError("down")

    monkeypatch.setattr(vinit.requests, "get", down)
    return tmp_path / ".config" / "vipr" / "config.toml"


def _claude(monkeypatch):
    monkeypatch.setattr(vinit.shutil, "which", lambda n: "/bin/claude" if n == "claude" else None)
    monkeypatch.setattr(vinit.subprocess, "run", lambda *a, **k: _R(0, "1.0"))


def test_claude_found(env, monkeypatch):
    _claude(monkeypatch)
    assert vinit.main(["--yes"]) == 0
    d = tomllib.loads(env.read_text())
    assert d["llm"]["provider"] == "claude-cli"
    assert d["llm"]["roles"]["plan"]["model"] == "haiku"
    assert d["llm"]["embed"] == {"provider": "ollama", "model": "nomic-embed-text"}


def test_claude_prints_setup_token_hint(env, monkeypatch, capsys):
    _claude(monkeypatch)
    vinit.main(["--yes"])
    out = capsys.readouterr().out
    assert "claude setup-token" in out and "CLAUDE_CODE_OAUTH_TOKEN" in out


def test_openai_key(env, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-123")
    vinit.main(["--yes"])
    text = env.read_text()
    assert tomllib.loads(text)["llm"]["provider"] == "openai"
    assert "sk-secret-123" not in text


def test_nothing_is_ollama(env):
    vinit.main(["--yes"])
    assert tomllib.loads(env.read_text())["llm"]["provider"] == "ollama"


def test_existing_kept_without_force(env, monkeypatch, capsys):
    env.parent.mkdir(parents=True)
    env.write_text("old = 1\n")
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    vinit.main([])
    assert env.read_text() == "old = 1\n"
    assert "old = 1" in capsys.readouterr().out
    vinit.main(["--yes", "--force"])
    assert "llm" in tomllib.loads(env.read_text())


def test_loads_via_apply(env, monkeypatch):
    _claude(monkeypatch)
    vinit.main(["--yes"])
    monkeypatch.setattr(config, "LLM_PROVIDER", "x")
    apply_llm_config_section(tomllib.loads(env.read_text())["llm"])
    assert config.LLM_PROVIDER == "claude-cli"
    assert config.LLM_ROLE_OVERRIDES["planner"]["model"] == "haiku"


def test_prompt_enter_accepts(env, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: "")
    vinit.main([])
    assert tomllib.loads(env.read_text())["llm"]["provider"] == "ollama"


def test_subprocess_timeout_tolerated(env, monkeypatch):
    monkeypatch.setattr(vinit.shutil, "which", lambda n: "/bin/x")

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(vinit.subprocess, "run", boom)
    assert vinit.main(["--yes"]) == 0


@pytest.fixture
def skills(env, monkeypatch):
    _claude(monkeypatch)
    calls = []

    def run(cmd, *a, **k):
        if cmd[0] == "bash":
            calls.append(cmd)
            return _R(0)
        return _R(0, "1.0")

    monkeypatch.setattr(vinit.subprocess, "run", run)
    return calls


def _script():
    return str(vinit.Path(vinit.__file__).parents[1] / "claude-workflow" / "install.sh")


def test_skills_yes_runs_installer(skills, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: "y")
    vinit.main([])
    assert skills == [["bash", _script()]]


def test_skills_default_no(skills, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: "")
    vinit.main([])
    assert skills == []


def test_skills_flag_skips_question(skills, monkeypatch):
    asked = []
    monkeypatch.setattr("builtins.input", lambda p="": asked.append(p) or "")
    vinit.main(["--yes", "--skills"])
    assert skills == [["bash", _script()]]
    assert not any("skills" in p for p in asked)


def test_yes_does_not_imply_skills(skills):
    vinit.main(["--yes"])
    assert skills == []


def test_skills_not_asked_without_claude(env, monkeypatch):
    asked = []
    monkeypatch.setattr("builtins.input", lambda p="": asked.append(p) or "")
    vinit.main([])
    assert not any("skills" in p for p in asked)


def test_skills_missing_dir_prints_hint(skills, monkeypatch, capsys):
    monkeypatch.setattr(vinit, "_skills_script", lambda: vinit.Path("/nonexistent/install.sh"))
    vinit.main(["--yes", "--skills"])
    assert skills == []
    assert "skills need the git install: curl -fsSL" in capsys.readouterr().out
