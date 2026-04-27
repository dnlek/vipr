import difflib
import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

_FUZZY_MAX_SEARCH_LEN = 500
_FUZZY_CUTOFF = 0.85

EDIT_RETRY_SYSTEM = """\
You are a code editor. Search strings failed to match in their target files.
For each failed edit, provide a corrected search string that is an EXACT verbatim substring of the file.
Return ONLY a JSON array:
[{"path": "...", "search": "<exact verbatim text from file>", "replace": "<same replacement as before>"}]
The search value must appear literally in the file content shown."""


def apply_edits(edits: list[dict], work_dir: Path) -> list[dict]:
    failed: list[dict] = []
    for edit in edits:
        path = work_dir / edit["path"]
        search: str = edit["search"]
        replace: str = edit["replace"]

        if not path.exists():
            log.warning("Edit target does not exist: %s", edit["path"])
            failed.append(edit)
            continue

        # 1. Exact match
        if _apply_exact(path, search, replace):
            log.info("  edit applied (exact): %s", edit["path"])
            continue

        content = path.read_text(encoding="utf-8")

        # 2. Normalized match
        actual = _normalized_match(content, search)
        if actual is not None:
            path.write_text(content.replace(actual, replace, 1), encoding="utf-8")
            log.info("  edit applied (normalized): %s", edit["path"])
            continue

        # 3. Fuzzy match (skip for large search blocks — LLM retry handles those better)
        if len(search) <= _FUZZY_MAX_SEARCH_LEN:
            actual = _fuzzy_match(content, search)
            if actual is not None:
                path.write_text(content.replace(actual, replace, 1), encoding="utf-8")
                log.info("  edit applied (fuzzy): %s", edit["path"])
                continue

        log.warning("  edit failed (no match): %s — search: %r...", edit["path"], search[:80])
        failed.append(edit)

    return failed


def retry_edits_with_llm(failed_edits: list[dict], work_dir: Path) -> list[dict]:
    from .llm import ollama_chat_json

    # Group by file so we make one LLM call per file, not one per edit
    by_file: dict[str, list[dict]] = {}
    for edit in failed_edits:
        by_file.setdefault(edit["path"], []).append(edit)

    corrected: list[dict] = []
    for file_path, edits in by_file.items():
        path = work_dir / file_path
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            log.warning("Cannot read %s for LLM edit retry", file_path)
            continue

        edits_desc = "\n".join(
            f"  Edit {i + 1}:\n    search: {e['search']!r}\n    replace: {e['replace']!r}"
            for i, e in enumerate(edits)
        )
        messages = [
            {"role": "system", "content": EDIT_RETRY_SYSTEM},
            {"role": "user", "content": (
                f"File: {file_path}\n\n"
                f"File content:\n{content}\n\n"
                f"Failed edits (search strings not found in file):\n{edits_desc}\n\n"
                "Return a JSON array with corrected search strings."
            )},
        ]
        total_chars = sum(len(m["content"]) for m in messages)
        log.info(
            "  edit-retry: %d failed edit(s) in %s | context≈%dtok",
            len(edits), file_path, total_chars // 4,
        )
        result = ollama_chat_json(messages, tag=f"edit-retry:{file_path}")

        if isinstance(result, list):
            corrected.extend(result)
        elif isinstance(result, dict):
            inner = result.get("edits") or result.get("new_files") or []
            corrected.extend(inner)
        else:
            log.warning("LLM edit retry for %s returned unexpected format", file_path)

    return corrected


# ── internal helpers ──────────────────────────────────────────────────────────

def _apply_exact(path: Path, search: str, replace: str) -> bool:
    content = path.read_text(encoding="utf-8")
    if search not in content:
        return False
    if content.count(search) > 1:
        log.warning("Search string appears %d times in %s — replacing first", content.count(search), path)
    path.write_text(content.replace(search, replace, 1), encoding="utf-8")
    return True


def _normalized_match(content: str, search: str) -> str | None:
    def norm(line: str) -> str:
        return re.sub(r"\s+", " ", line.strip())

    content_lines = content.splitlines(keepends=True)
    search_lines = search.splitlines(keepends=True)
    n = len(search_lines)
    if n == 0:
        return None

    norm_content = [norm(l) for l in content_lines]
    norm_search = [norm(l) for l in search_lines]

    for i in range(len(content_lines) - n + 1):
        if norm_content[i : i + n] == norm_search:
            return "".join(content_lines[i : i + n])
    return None


def _fuzzy_match(content: str, search: str) -> str | None:
    content_lines = content.splitlines(keepends=True)
    search_lines = search.splitlines(keepends=True)
    n = max(1, len(search_lines))

    best_ratio = 0.0
    best_window: str | None = None

    for delta in (0, -1, 1):
        w = n + delta
        if w <= 0 or w > len(content_lines):
            continue
        for i in range(len(content_lines) - w + 1):
            window = "".join(content_lines[i : i + w])
            ratio = difflib.SequenceMatcher(None, search, window, autojunk=False).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_window = window

    return best_window if best_ratio >= _FUZZY_CUTOFF else None
