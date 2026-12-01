"""Agent tool: ranked list of Python paths (import frequency; optional keyword boost)."""

from pathlib import Path

from orchestrator.repo_map import format_repo_map


def run(args: dict, work_dir: Path, **_kwargs: object) -> str:
    raw_kw = args.get("keyword")
    keyword = (str(raw_kw).strip() if raw_kw is not None else "") or None
    return format_repo_map(work_dir, keyword=keyword, show_scores=True) or (
        "(no tracked .py files in this workspace)"
    )


ENTRY = {
    "description": (
        "List tracked Python files ranked by how many other project files import them. "
        "Optional keyword: paths/files containing that substring (path or content) rank first, "
        "ordered by keyword hit count then import rank."
    ),
    "params": {
        "keyword": (
            "optional substring — prioritize paths and files where it appears "
            "(case-insensitive)"
        ),
    },
    "handler": run,
}
