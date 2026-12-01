import difflib
import logging
import re
from pathlib import Path

from .llm import ollama_chat_json

log = logging.getLogger(__name__)

_FUZZY_MAX_SEARCH_LEN = 500
_FUZZY_CUTOFF = 0.85


def line_change_stats(before: str, after: str) -> tuple[int, int]:
    """Approximate (lines_added, lines_removed) from full-file before/after text."""
    a, b = before.splitlines(), after.splitlines()
    sm = difflib.SequenceMatcher(a=a, b=b)
    added = removed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    return added, removed


EDIT_RETRY_SYSTEM = """\
You are a code editor. Search strings failed to match in their target files.
For each failed edit, provide a corrected search string that is an EXACT verbatim substring \
of the file.
Return ONLY a JSON array:
[{"path": "...", "search": "<exact verbatim text from file>", \
"replace": "<same replacement as before>"}]
The search value must appear literally in the file content shown."""

EDIT_SPLIT_SYSTEM = """\
You are a code editor. An edit block is too large (its search string spans too many lines).
Break it into smaller, focused edits — each covering exactly one logical change.
Use the file content shown to write EXACT verbatim search strings.

Return ONLY a JSON array of smaller edits:
[{"path": "...", "search": "<exact verbatim text>", "replace": "<replacement>"}]

Rules:
- Each "search" must be an EXACT verbatim substring of the file content shown.
- Split by logical change: one function call, one import, one expression, one statement.
- Aim for ≤ 10 lines per search block.
- Together, all returned edits must achieve the same net change as the original single edit.
- Do NOT include unchanged lines that aren't needed to identify the location."""


def apply_edits(edits: list[dict], work_dir: Path) -> list[dict]:
    failed: list[dict] = []
    first_snapshot: dict[str, str] = {}
    for edit in edits:
        path = work_dir / edit["path"]
        search: str = edit["search"]
        replace: str = edit["replace"]

        if not path.exists():
            log.warning("Edit target does not exist: %s", edit["path"])
            failed.append(edit)
            continue

        rel = edit["path"]
        if rel not in first_snapshot:
            first_snapshot[rel] = path.read_text(encoding="utf-8")

        n_search = len(search.splitlines()) if search else 0
        n_replace = len(replace.splitlines()) if replace else 0

        # 1. Exact match
        if _apply_exact(path, search, replace):
            log.info(
                "  edit applied (exact): %s (replaced block ~%d→%d lines)",
                rel,
                n_search,
                n_replace,
            )
            continue

        content = path.read_text(encoding="utf-8")

        # 2. Normalized match
        actual = _normalized_match(content, search)
        if actual is not None:
            path.write_text(content.replace(actual, replace, 1), encoding="utf-8")
            log.info(
                "  edit applied (normalized): %s (replaced block ~%d→%d lines)",
                rel,
                n_search,
                n_replace,
            )
            continue

        # 3. Fuzzy match (skip for large search blocks — LLM retry handles those better)
        if len(search) <= _FUZZY_MAX_SEARCH_LEN:
            actual = _fuzzy_match(content, search)
            if actual is not None:
                path.write_text(content.replace(actual, replace, 1), encoding="utf-8")
                log.info(
                    "  edit applied (fuzzy): %s (replaced block ~%d→%d lines)",
                    rel,
                    n_search,
                    n_replace,
                )
                continue

        log.warning("  edit failed (no match): %s — search: %r...", edit["path"], search[:80])
        failed.append(edit)

    for rel, before in first_snapshot.items():
        p = work_dir / rel
        if not p.exists():
            continue
        after = p.read_text(encoding="utf-8")
        if before != after:
            added, removed = line_change_stats(before, after)
            log.info("  file delta %s +%d -%d lines (after applied edits)", rel, added, removed)

    return failed


def retry_edits_with_llm(failed_edits: list[dict], work_dir: Path) -> list[dict]:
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
        result = ollama_chat_json(messages, tag=f"edit-retry:{file_path}", role="edit")

        if isinstance(result, list):
            corrected.extend(result)
        elif isinstance(result, dict):
            inner = result.get("edits") or result.get("new_files") or []
            corrected.extend(inner)
        else:
            log.warning("LLM edit retry for %s returned unexpected format", file_path)

    return corrected


def split_large_edits(edits: list[dict], work_dir: Path, max_lines: int) -> list[dict]:
    """
    For each edit whose search block exceeds max_lines, ask the LLM to split it into
    smaller focused edits. Falls back to the original edit if splitting fails.
    Edits within the limit are returned unchanged.
    """
    if max_lines <= 0:
        return edits

    result: list[dict] = []
    for edit in edits:
        n_lines = edit.get("search", "").count("\n") + 1
        if n_lines <= max_lines:
            result.append(edit)
            continue
        log.info(
            "  edit-split: %s search is %d lines (max %d) — requesting split",
            edit["path"], n_lines, max_lines,
        )
        splits = _split_one_edit(edit, work_dir)
        if splits:
            result.extend(splits)
        else:
            log.warning("  edit-split: split failed — keeping original %d-line edit for %s",
                        n_lines, edit["path"])
            result.append(edit)
    return result


def _split_one_edit(edit: dict, work_dir: Path) -> list[dict]:
    """Ask the LLM to break a single oversized edit into multiple smaller ones."""
    file_path = edit["path"]
    p = work_dir / file_path
    try:
        content = p.read_text(encoding="utf-8")
    except OSError:
        log.warning("  edit-split: cannot read %s", file_path)
        return []

    n_lines = edit["search"].count("\n") + 1
    messages = [
        {"role": "system", "content": EDIT_SPLIT_SYSTEM},
        {"role": "user", "content": (
            f"File: {file_path}\n\n"
            f"File content:\n{content}\n\n"
            f"Oversized edit ({n_lines} lines of search) to split:\n"
            f"  search: {edit['search']!r}\n"
            f"  replace: {edit['replace']!r}\n\n"
            "Return a JSON array of smaller edits that together achieve the same result."
        )},
    ]
    total_chars = sum(len(m["content"]) for m in messages)
    log.info("  edit-split: %s | context≈%dtok", file_path, total_chars // 4)

    result = ollama_chat_json(
        messages, temperature=0.05, tag=f"edit-split:{file_path}", role="edit"
    )
    if isinstance(result, list) and result:
        log.info("  edit-split: split %d-line edit → %d smaller edit(s)", n_lines, len(result))
        return result
    log.warning("  edit-split: unexpected LLM response type: %s", type(result).__name__)
    return []


# ── internal helpers ──────────────────────────────────────────────────────────

def _apply_exact(path: Path, search: str, replace: str) -> bool:
    content = path.read_text(encoding="utf-8")
    if search not in content:
        return False
    if content.count(search) > 1:
        log.warning(
            "Search string appears %d times in %s — replacing first", content.count(search), path
        )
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

    norm_content = [norm(ln) for ln in content_lines]
    norm_search = [norm(ln) for ln in search_lines]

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
