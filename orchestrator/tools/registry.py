"""Assembled tool registry for the agent loop."""

from __future__ import annotations

from orchestrator.tools.apply_patch import ENTRY as _apply_patch
from orchestrator.tools.get_chunk_text import ENTRY as _get_chunk_text
from orchestrator.tools.get_chunks import ENTRY as _get_chunks
from orchestrator.tools.get_code import ENTRY as _get_code
from orchestrator.tools.get_function import ENTRY as _get_function
from orchestrator.tools.get_lines import ENTRY as _get_lines
from orchestrator.tools.move_path import ENTRY as _move_path
from orchestrator.tools.repo_map import ENTRY as _repo_map
from orchestrator.tools.run_command import ENTRY as _run_command
from orchestrator.tools.run_linter import ENTRY as _run_linter
from orchestrator.tools.run_tests import ENTRY as _run_tests
from orchestrator.tools.search_file import ENTRY as _search_file
from orchestrator.tools.search_repo import ENTRY as _search_repo
from orchestrator.tools.vector_search import ENTRY as _vector_search

TOOL_REGISTRY: dict[str, dict] = {
    "apply_patch": _apply_patch,
    "get_chunk_text": _get_chunk_text,
    "get_chunks": _get_chunks,
    "get_code": _get_code,
    "get_function": _get_function,
    "get_lines": _get_lines,
    "move_path": _move_path,
    "search_file": _search_file,
    "search_repo": _search_repo,
    "vector_search": _vector_search,
    "run_command": _run_command,
    "run_tests": _run_tests,
    "run_linter": _run_linter,
    "repo_map": _repo_map,
}
