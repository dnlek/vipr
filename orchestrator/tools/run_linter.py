"""Agent tool: run configured cycle linters and return a short summary."""

from pathlib import Path

from orchestrator import config
from orchestrator.executor import run_tools
from orchestrator.tools.summarize import summarize_linter_results


def run(args: dict, work_dir: Path, branch: str, task_id: str) -> str:
    del args  # unused
    tools = [t for t in config.CYCLE_TOOLS if t.get("type", "lint") in ("lint", "")]
    if not tools:
        tools = config.CYCLE_TOOLS
    if not tools:
        return "No linter tools configured in [cycle].tools"
    return summarize_linter_results(run_tools(tools, work_dir, branch, task_id))


ENTRY = {
    "description": (
        "Run configured [cycle].tools linters; returns a short summary "
        "(e.g. 'linter ok' or up to 10 issues + total count)"
    ),
    "params": {},
    "handler": run,
}
