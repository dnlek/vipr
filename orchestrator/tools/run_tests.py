"""Agent tool: run configured cycle test commands and return a short summary."""

from pathlib import Path

from orchestrator import config
from orchestrator.executor import run_tools
from orchestrator.tools.summarize import summarize_test_results


def run(args: dict, work_dir: Path, branch: str, task_id: str) -> str:
    del args  # unused
    tools = [t for t in config.CYCLE_TOOLS if t.get("type", "test") in ("test", "")]
    if not tools:
        tools = config.CYCLE_TOOLS
    if not tools:
        return "No test tools configured in [cycle].tools"
    return summarize_test_results(run_tools(tools, work_dir, branch, task_id))


ENTRY = {
    "description": (
        "Run configured [cycle].tools tests; returns a short summary "
        "(e.g. 'tests ok' or a few failures + count of the rest)"
    ),
    "params": {},
    "handler": run,
}
