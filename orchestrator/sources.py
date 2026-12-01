"""Task sources: where a run's task list comes from.

A source returns plain task dicts (``id``, ``title``, ``description``, optional extras). The
engine never knows which source produced them. Sources raise :class:`TaskSourceError` instead of
exiting, so each frontend decides how to report a failure.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

REQUIRED_TASK_FIELDS = ("id", "title", "description")


class TaskSourceError(RuntimeError):
    """A task source could not produce a valid task list."""


class TaskSource(Protocol):
    def load(self) -> list[dict]: ...


class InlineSource:
    """Tasks given as command-line titles."""

    def __init__(self, titles: Iterable[str]) -> None:
        self.titles = list(titles)

    def load(self) -> list[dict]:
        return [
            {"id": f"local__{i}", "title": t, "description": t}
            for i, t in enumerate(self.titles)
        ]


class JsonFileSource:
    """Tasks from a JSON array file; every entry needs ``id``, ``title`` and ``description``."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> list[dict]:
        if not self.path.exists():
            raise TaskSourceError(f"Tasks file not found: {self.path}")
        tasks: list[dict] = json.loads(self.path.read_text())
        for t in tasks:
            for field in REQUIRED_TASK_FIELDS:
                if field not in t:
                    raise TaskSourceError(f"Task missing required field '{field}': {t}")
        return tasks


class GitHubIssuesSource:
    """Open (or filtered) GitHub issues, bugs first, then ascending issue number."""

    def __init__(
        self,
        labels: list[str] | None,
        state: str,
        fetch: Callable[..., list[dict]] | None = None,
    ) -> None:
        self.labels = labels or None
        self.state = state
        if fetch is None:
            from .github import fetch_github_issues

            fetch = fetch_github_issues
        self._fetch = fetch

    def load(self) -> list[dict]:
        tasks = self._fetch(labels=self.labels, state=self.state)
        if not tasks:
            raise TaskSourceError("No tasks found. Create GitHub issues or pass --tasks <file>.")
        tasks.sort(
            key=lambda t: (
                0 if "bug" in t.get("tags", []) else 1,
                t.get("_github_issue_number", 0),
            )
        )
        return tasks


def filter_only(tasks: list[dict], only: list[str] | None) -> list[dict]:
    """Keep only the task ids in ``only`` (no-op when ``only`` is empty)."""
    if not only:
        return tasks
    return [t for t in tasks if t["id"] in only]
