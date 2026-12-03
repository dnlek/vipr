"""`claude -p` CLI provider: billed to the Claude subscription, no API key."""

from __future__ import annotations

import json
import shutil
import subprocess

from .base import ChatResult

_DEFAULT_MODEL = "haiku"


def check() -> bool:
    return shutil.which("claude") is not None


def chat(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    model: str | None,
    think: bool | None = None,
) -> ChatResult:
    # shortcut: the CLI has no flags for temperature/max_tokens, so both are ignored;
    # upgrade if the CLI grows them (or move to the API for sampling control).
    del temperature, max_tokens, think
    system: list[str] = []
    turns: list[str] = []
    for m in messages:
        # shortcut: no image input through the CLI; upgrade with the #33 phase-2 harness.
        if m.get("images"):
            raise RuntimeError("claude-cli provider does not support image messages")
        role, content = m.get("role"), str(m.get("content") or "")
        if role == "system":
            system.append(content)
        else:
            turns.append(f"{'Assistant' if role == 'assistant' else 'User'}: {content}")
    cmd = [
        "claude", "-p", "--model", (model or "").strip() or _DEFAULT_MODEL,
        "--output-format", "json",
    ]
    if system:
        cmd += ["--system-prompt", "\n\n".join(system)]
    p = subprocess.run(cmd, input="\n\n".join(turns), capture_output=True, text=True, check=False)
    try:
        data = json.loads(p.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        data = {}
    if p.returncode != 0 or not data or data.get("is_error"):
        detail = (p.stderr or "").strip() or str(data.get("result") or p.stdout).strip()
        raise RuntimeError(f"claude CLI failed (exit {p.returncode}): {detail[:2000]}")
    usage = data.get("usage") or {}
    cost = data.get("total_cost_usd")
    return ChatResult(
        text=str(data.get("result") or "").strip(),
        prompt_tokens=int(usage.get("input_tokens") or 0),
        completion_tokens=int(usage.get("output_tokens") or 0),
        cost_usd=float(cost) if cost is not None else None,
    )
