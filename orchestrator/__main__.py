import argparse
import difflib
import logging
import sys
from typing import Any

logger = logging.getLogger(__name__)

FIX_SYSTEM = """You are a coding assistant. Fix the code based on the feedback."""


def _file_delta(prev: str, curr: str, path: str) -> str:
    lines_a = prev.splitlines(keepends=True)
    lines_b = curr.splitlines(keepends=True)
    delta = list(difflib.unified_diff(lines_a, lines_b, fromfile=f"a/{path}", tofile=f"b/{path}"))
    return "".join(delta) if delta else "(unchanged)"


def apply_fixes(
    task: dict,
    current_files: list[dict],
    reviews: list[dict],
    prev_files: list[dict] | None = None,
    no_delta_context: bool = False,
) -> dict:
    if prev_files is None or no_delta_context:
        files_text = "\n\n".join(f"--- {f['path']} ---\n{f['content']}" for f in current_files)
        files_label = "Current implementation"
    else:
        prev_map = {f["path"]: f["content"] for f in prev_files}
        deltas = []
        for f in current_files:
            delta = _file_delta(prev_map.get(f["path"], ""), f["content"], f["path"])
            deltas.append(f"--- {f['path']} ({len(f['content'].splitlines())} lines) ---\n{delta}")
        files_text = "\n\n".join(deltas)
        files_label = "Changes since last cycle (unified diff)"

    if prev_files and not no_delta_context:
        full_files_text = "\n\n".join(f"--- {f['path']} ---\n{f['content']}" for f in current_files)
        if len(files_text) > len(full_files_text):
            files_text = full_files_text
            files_label = "Current implementation (delta larger than full content, sending full)"

    # Simulate LLM call
    result = {
        "files": current_files,
        "needs_more_fixes": False,
    }

    if prev_files and not no_delta_context:
        saved = sum(len(f["content"]) for f in current_files) - len(files_text)
        result["tokens_saved"] = max(0, saved // 4)
        logger.info(f"Cycle fix context: delta mode saved ~{result['tokens_saved']} tokens vs full-content")

    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-delta-context", action="store_true", help="Disable delta context mode")
    args = parser.parse_args()

    # ... rest of main logic ...
