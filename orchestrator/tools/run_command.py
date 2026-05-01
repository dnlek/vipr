"""Agent tool: run a shell command (gated by AGENT_ALLOW_RUN_COMMAND)."""

import subprocess
from pathlib import Path

from orchestrator import config
from orchestrator.tools._constants import MAX_CMD_CHARS


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    if not config.AGENT_ALLOW_RUN_COMMAND:
        return (
            "run_command is disabled. "
            "Set agent.allow_run_command = true in .orchestrator.toml to enable."
        )
    cmd = str(args.get("cmd", "")).strip()
    if not cmd:
        return "Error: cmd is required"
    try:
        r = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=30, cwd=work_dir
        )
    except subprocess.TimeoutExpired:
        return "Error: command timed out after 30s"
    except Exception as e:
        return f"Error: {e}"
    else:
        out = (r.stdout + r.stderr).strip()
        if len(out) > MAX_CMD_CHARS:
            half = MAX_CMD_CHARS // 2
            out = out[:half] + "\n... [truncated] ...\n" + out[-half:]
        return out or f"(exit {r.returncode}, no output)"


ENTRY = {
    "description": (
        "Run a shell command in the project directory (requires allow_run_command config)"
    ),
    "params": {"cmd": "shell command"},
    "handler": run,
}
