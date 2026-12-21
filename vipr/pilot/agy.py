"""Run one todo step with the Antigravity CLI (`agy -p`) instead of a Claude subagent."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .claude import SKILL_DIR

_AGENT = SKILL_DIR.parents[1] / "agents" / "code-writer.md"
_ALLOW = ["pytest", "uv run pytest", "npx vitest", "npx tsc"]
_MODEL = "claude-sonnet-5-5-medium"


def _body(text: str) -> str:
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return text.strip()


def _cfg(root: Path) -> dict:
    try:
        c = json.loads((root / ".autopilot" / "config.json").read_text()).get("agy")
    except (OSError, ValueError, AttributeError):
        return {}
    return c if isinstance(c, dict) else {}


def run_agy(root: Path, step: str, model: str | None = None, timeout: float = 1800) -> dict:
    root = Path(root)
    cfg = _cfg(root)
    allow = cfg.get("allow") or _ALLOW
    model = model or cfg.get("model") or _MODEL
    res = {"ok": False, "model": model, "report": "", "denied": [],
           "tokens_in": 0, "tokens_out": 0, "error": None}
    prompt = (
        f"{_body(_AGENT.read_text())}\n\n{step}\n\n"
        "Do not edit todo.md or CHANGELOG.md. Do not commit. Read files with your file tools; "
        f"run only these commands, one at a time, no pipes or `&&`: {', '.join(allow)}"
    )
    settings = json.dumps({"permissions": {"allow": [f"command({a})" for a in allow]}})
    argv = ["agy", "-p", prompt, "--model", model, "--mode", "accept-edits",
            "--settings", settings, "--output-format", "json"]
    try:
        p = subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=timeout)
    except FileNotFoundError:
        res["error"] = "agy not found on PATH"
        return res
    except subprocess.TimeoutExpired:
        res["error"] = f"timeout after {timeout}s"
        return res
    except OSError as e:
        res["error"] = str(e)
        return res
    try:
        d = json.loads(p.stdout)
        if not isinstance(d, dict):
            raise TypeError("not an object")
    except (ValueError, TypeError):
        res["error"] = f"bad JSON from agy (exit {p.returncode}): {p.stderr.strip()[:200]}"
        return res
    usage = d.get("usage") if isinstance(d.get("usage"), dict) else {}
    res["report"] = str(d.get("response") or "")
    res["denied"] = list(d.get("denied_actions") or [])
    res["tokens_in"] = int(usage.get("input_tokens") or 0)
    res["tokens_out"] = int(usage.get("output_tokens") or 0)
    if p.returncode != 0:
        res["error"] = f"exit {p.returncode}: {p.stderr.strip()[:200]}"
    elif d.get("status") != "SUCCESS":
        res["error"] = f"status {d.get('status')}"
    elif res["denied"]:
        res["error"] = "denied actions"
    elif not res["report"].strip():
        res["error"] = "empty response"
    else:
        res["ok"] = True
    return res


def quota(model: str, timeout: float = 30) -> int | None:
    """Lowest remaining % in the model's pool from `agy usage`; None when unknown."""
    try:
        p = subprocess.run(["agy", "usage"], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    pool = "gemini models" if model.startswith("gemini") else "claude and gpt models"
    pcts = []
    for line in p.stdout.splitlines():
        cols = [c.strip() for c in line.split("\t")]
        val = cols[2][:-1] if len(cols) >= 3 else ""
        if cols[0].lower() == pool and cols[2].endswith("%") and val.isdigit():
            pcts.append(int(val))
    return min(pcts) if pcts else None
