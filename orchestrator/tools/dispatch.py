"""Execute tools and build prompt fragments."""

from __future__ import annotations

import logging
from pathlib import Path

from orchestrator.tools.registry import TOOL_REGISTRY

log = logging.getLogger(__name__)


def execute_tool(name: str, args: dict, work_dir: Path, branch: str = "", task_id: str = "") -> str:
    """Dispatch a tool call by name. Returns the result as a string."""
    entry = TOOL_REGISTRY.get(name)
    if not entry:
        available = ", ".join(TOOL_REGISTRY)
        return f"Error: unknown tool '{name}'. Available: {available}"
    param_str = ", ".join(f"{k}={v!r}" for k, v in args.items()) if args else ""
    log.info("  [tool] %s(%s)", name, param_str)
    try:
        result = entry["handler"](args, work_dir=work_dir, branch=branch, task_id=task_id)
    except Exception as e:
        log.warning("  [tool] %s raised: %s", name, e)
        result = f"Error: {e}"
    log.info("  [tool] %s → %d chars", name, len(result))
    tests_ok = result.startswith("tests ok") or result.startswith("No test tools configured")
    linter_ok = result.startswith("linter ok") or result.startswith("No linter tools configured")
    if (name == "run_tests" and not tests_ok) or (name == "run_linter" and not linter_ok):
        log.warning("  [tool] %s output (failures / summary):\n%s", name, result)
    return result


def build_tools_prompt(enabled_tools: list[str] | None = None) -> str:
    """Return the tool documentation block to prepend to a system prompt."""
    subset = (
        {k: v for k, v in TOOL_REGISTRY.items() if k in enabled_tools}
        if enabled_tools is not None
        else TOOL_REGISTRY
    )
    if not subset:
        return ""
    lines = [
        "## Available Tools",
        "",
        'To call a tool, output ONLY a JSON object with a "tool" key:',
        '  {"tool": "tool_name", "args": {"param": "value"}}',
        "",
        "Tools:",
    ]
    for tname, entry in subset.items():
        params_str = (
            ", ".join(f"{k}: {v}" for k, v in entry["params"].items())
            if entry["params"]
            else "(no args)"
        )
        lines.append(f"  {tname}({params_str}) — {entry['description']}")
    lines += [
        "",
        "Call tools as many times as needed. When you have enough context,",
        'output the final JSON response (no "tool" key).',
    ]
    return "\n".join(lines)
