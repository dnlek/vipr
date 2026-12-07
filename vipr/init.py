"""``vipr init``: detect the environment and write ``~/.config/vipr/config.toml``."""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

import requests

from orchestrator import config
from orchestrator.llm_roles import _PROVIDER_ENV_KEYS, get_api_key_for_provider

_PHASES = ("plan", "implement", "review")


def _ok(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _ollama() -> tuple[bool, bool]:
    """(up, embed model pulled)."""
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=1)
        r.raise_for_status()
        names = [str(m.get("name", "")) for m in r.json().get("models", [])]
    except Exception:
        return False, False
    base = config.DEFAULT_EMBED_MODEL
    return True, any(n == base or n.startswith(base + ":") for n in names)


def detect() -> dict:
    claude = bool(shutil.which("claude")) and _ok(["claude", "--version"])
    keys = [p for p in _PROVIDER_ENV_KEYS if p != "ollama" and get_api_key_for_provider(p)]
    up, pulled = _ollama()
    gh = bool(shutil.which("gh")) and _ok(["gh", "auth", "status"])
    return {
        "claude": claude,
        "claude_dir": (Path.home() / ".claude").is_dir(),
        "keys": keys,
        "ollama": up,
        "embed_pulled": pulled,
        "gh": gh,
    }


def _ask(label: str, default: str, yes: bool) -> str:
    if yes:
        return default
    return input(f"{label} [{default}]: ").strip() or default


_GIT_INSTALL = "curl -fsSL https://raw.githubusercontent.com/dnlek/vipr/main/install.sh | sh"


def _skills_script() -> Path:
    return Path(__file__).parents[1] / "claude-workflow" / "install.sh"


def _install_skills() -> None:
    script = _skills_script()
    if not script.is_file():
        print(f"skills need the git install: {_GIT_INSTALL}")
        return
    subprocess.run(["bash", str(script)], check=False)


def _toml(provider: str, model: str | None, eprov: str, emodel: str) -> str:
    out = [f'[llm]\nprovider = "{provider}"\n']
    if model:
        out += [f'[llm.roles.{p}]\nmodel = "{model}"\n' for p in _PHASES]
    out.append(f'[llm.embed]\nprovider = "{eprov}"\nmodel = "{emodel}"\n')
    return "\n".join(out)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="vipr init")
    ap.add_argument("--yes", action="store_true", help="accept all defaults")
    ap.add_argument("--force", action="store_true", help="overwrite an existing config")
    ap.add_argument("--skills", action="store_true", help="install Claude skills, no prompt")
    ns = ap.parse_args(argv)

    d = detect()
    if d["claude"]:
        provider, model = "claude-cli", "haiku"
    elif d["keys"]:
        provider, model = d["keys"][0], None
    else:
        provider, model = "ollama", None

    def yn(v: bool) -> str:
        return "found" if v else "not found"

    print(f"{'claude CLI':<14}{yn(d['claude'])}")
    print(f"{'~/.claude/':<14}{yn(d['claude_dir'])}")
    print(f"{'API keys':<14}{', '.join(d['keys']) or 'not found'}")
    print(f"{'Ollama':<14}{yn(d['ollama'])}"
          + (f" ({config.DEFAULT_EMBED_MODEL} {'pulled' if d['embed_pulled'] else 'not pulled'})"
             if d["ollama"] else ""))
    print(f"{'gh auth':<14}{yn(d['gh'])}")
    if d["claude"]:
        print("note: unattended runs need CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token` "
              "(uses subscription quota).")
    if not d["ollama"]:
        print("note: Ollama is down; retrieval falls back to BM25.")

    if d["claude"]:
        want = ns.skills or (
            not ns.yes
            and input(
                "Install vipr's Claude Code skills and agents into ~/.claude "
                "(todo, next, pilot, ...)? "
                "existing files are backed up to *.bak [y/N]: "
            ).strip().lower() == "y"
        )
        if want:
            _install_skills()

    provider = _ask("LLM provider", provider, ns.yes)
    if provider == "claude-cli" or model:
        model = _ask("Model", model or "haiku", ns.yes)
    eprov = _ask("Embed provider", "ollama", ns.yes)
    emodel = _ask("Embed model", config.DEFAULT_EMBED_MODEL, ns.yes)

    new = _toml(provider, model, eprov, emodel)
    path = config.user_vipr_config_path()
    if path.exists():
        print(f"existing {path}:\n{path.read_text()}\nnew:\n{new}")
        if not ns.force and (ns.yes or input("Overwrite? [y/N]: ").strip().lower() != "y"):
            print("kept existing config.")
            return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new)
    print(f"{'using':<14}{provider}" + (f"/{model}" if model else "") + f", embed {eprov}/{emodel}")
    print(f"wrote {path}")
    return 0
