"""
ReAct-style agent loop for tool-assisted LLM phases.

Each round the LLM either:
  - Outputs {"tool": "name", "args": {...}}  → tool is executed, result fed back
  - Outputs the final JSON structure          → loop exits and returns it

Returns the parsed final JSON, or None if max_rounds is exhausted.
"""
import logging
from pathlib import Path
from typing import Any

from . import config
from . import progress as _progress
from .llm import _log_thinking, extract_json, ollama_chat, preview_unparsed_response
from .tools import execute_tool

log = logging.getLogger(__name__)

_MAX_TOOL_OUTPUT_CHARS = 8000


def run_agent_loop(
    messages: list[dict],
    work_dir: Path,
    branch: str = "",
    task_id: str = "",
    max_rounds: int | None = None,
    model: str | None = None,
    tag: str = "agent",
    max_tokens: int = 8192,
) -> Any:
    """
    Run a tool-use loop over messages until the LLM produces final output or
    max_rounds is reached.

    Tool calls are identified by presence of a "tool" key in the parsed JSON.
    Any other parsed JSON dict is treated as the final output.
    """
    effective_max = max_rounds if max_rounds is not None else config.AGENT_MAX_ROUNDS
    history = list(messages)

    for round_num in range(1, effective_max + 1):
        log.info("  [%s] agent round %d/%d", tag, round_num, effective_max)
        raw = ollama_chat(
            history,
            temperature=0.1,
            max_tokens=max_tokens,
            model=model,
            tag=tag,
            think=False,
        )
        _log_thinking(raw, tag)

        parsed = extract_json(raw)

        if parsed is None:
            log.warning(
                "  [%s] no JSON in response — asking for valid JSON\npreview:\n%s",
                tag,
                preview_unparsed_response(raw or "", max_chars=2500),
            )
            history.append({"role": "assistant", "content": raw or ""})
            retry = (
                'Reply with ONLY a JSON object: either a tool call '
                '{"tool": "name", "args": {...}} or the final output JSON.'
            )
            if tag == "implement":
                retry += (
                    " For implement: final JSON must use keys new_files and/or edits only — "
                    "no markdown code fences, no prose, no rewritten full modules unless the path "
                    "is genuinely new."
                )
            elif tag == "plan":
                retry += (
                    ' For plan: final JSON must include "steps" (list of short imperative lines), '
                    '"files_to_touch", "new_files", "approach", "notes" — no markdown fences, no prose.'
                )
            history.append({"role": "user", "content": retry})
            continue

        if isinstance(parsed, dict) and "tool" in parsed:
            tool_name = str(parsed.get("tool", ""))
            tool_args = parsed.get("args") or {}
            if not isinstance(tool_args, dict):
                tool_args = {}

            _progress.tool_event(_progress.format_tool_label(tool_name, tool_args))
            arg_preview = repr(tool_args)
            if len(arg_preview) > 400:
                arg_preview = arg_preview[:400] + "…"
            log.info("  [%s] tool call → %s args=%s", tag, tool_name, arg_preview)
            result = execute_tool(tool_name, tool_args, work_dir, branch, task_id)
            if len(result) > _MAX_TOOL_OUTPUT_CHARS:
                half = _MAX_TOOL_OUTPUT_CHARS // 2
                result = result[:half] + "\n... [truncated] ...\n" + result[-half:]

            history.append({"role": "assistant", "content": raw})
            history.append({
                "role": "user",
                "content": f"Tool result [{tool_name}]:\n{result}",
            })
            continue

        if isinstance(parsed, dict):
            keys = list(parsed.keys())
            log.info("  [%s] final output at round %d keys=%s", tag, round_num, keys)
            if "new_files" in parsed or "edits" in parsed:
                n_n = len(parsed.get("new_files") or [])
                n_e = len(parsed.get("edits") or [])
                log.info(
                    "  [%s] implementation payload: new_files=%d edits=%d",
                    tag,
                    n_n,
                    n_e,
                )
        else:
            log.info("  [%s] final output at round %d (non-dict)", tag, round_num)
        return parsed

    log.warning("  [%s] max rounds (%d) reached without final output", tag, effective_max)
    return None
