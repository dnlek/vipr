"""Run loop: execute a task list one by one and record the results.

The engine takes its task runner and state store as arguments. It does not read global config,
prompt the user, or print a report. Frontends (CLI, daemon, API) do those.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from .state import RunStateStore
from .usage import BudgetExceeded

log = logging.getLogger(__name__)

TaskRunner = Callable[[dict, str, str | None], dict]


def _failed_result(task: dict, status: str) -> dict:
    return {
        "task_id": task["id"],
        "task_title": task["title"],
        "status": status,
        "good_to_go": False,
        "cycles_completed": 0,
        "final_score": None,
        "avg_scores_per_cycle": [],
    }


class Engine:
    def __init__(self, run_task: TaskRunner, state: RunStateStore) -> None:
        self.run_task = run_task
        self.state = state

    def run(self, tasks: list[dict], base_branch: str, pr_base: str | None = None) -> list[dict]:
        """Run each task in order. Stop after an interrupt. Crashes are recorded, not raised."""
        results: list[dict] = []
        over_budget = False
        for i, task in enumerate(tasks, 1):
            log.info("\nTask %d/%d", i, len(tasks))
            if over_budget:
                results.append(_failed_result(task, "budget"))
                continue
            try:
                results.append(self.run_task(task, base_branch, pr_base))
            except KeyboardInterrupt:
                log.warning("Interrupted — stopping after task %s", task["id"])
                results.append(_failed_result(task, "interrupted"))
                break
            except BudgetExceeded:
                log.warning("USD cap reached — task %s and the rest skipped", task["id"])
                results.append(_failed_result(task, "budget"))
                over_budget = True
            except Exception:
                log.exception("Task %s crashed", task["id"])
                results.append(_failed_result(task, "error"))
        self.state.write_run_summary(results)
        return results
