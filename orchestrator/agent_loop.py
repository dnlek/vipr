"""
ReAct-style agent loop for tool-assisted LLM phases.

Each round the LLM either:
  - Outputs {"tool": "name", "args": {...}}  → tool is executed, result fed back
  - Outputs the final JSON structure          → loop exits and returns it

Returns the parsed final JSON, or None if max_rounds is exhausted.

If the model issues the same tool call with identical args repeatedly, identical invocations
after ``AGENT_DUPLICATE_TOOL_STREAK_WARN`` are short-circuited (no re-execution) with a reminder;
after ``AGENT_DUPLICATE_TOOL_STREAK_ABORT`` the loop aborts with ``None``.
"""
import json
import logging
import re
from collections.abc import Collection
from pathlib import Path
from typing import Any

from . import config
from . import progress as _progress
from .index import _encoding
from .llm import _log_thinking, extract_json, ollama_chat, preview_unparsed_response
from .tools import execute_tool

log = logging.getLogger(__name__)

_REF_RE = re.compile(r"[\w./-]+\.\w+:\d+")


def _ntok(text: str) -> int:
    return len(_encoding().encode(text))


def _cut_tokens(text: str, n: int) -> str:
    return _encoding().decode(_encoding().encode(text)[:n])


def _cap_output(result: str, cap: int) -> str:
    """Over *cap* tokens: head + tail + every `path:line` line from the cut middle."""
    enc = _encoding()
    toks = enc.encode(result)
    if len(toks) <= cap:
        return result
    third = max(cap // 3, 1)
    head = enc.decode(toks[:third])
    tail = enc.decode(toks[-third:])
    middle = result[len(head): len(result) - len(tail)]
    mlines = middle.split("\n")
    refs: list[str] = []
    used = 0
    for ln in mlines:
        if _REF_RE.search(ln):
            t = _ntok(ln) + 1
            if used + t > third:
                break
            refs.append(ln)
            used += t
    out = head + f"\n... [{len(mlines)} lines cut] ...\n"
    if refs:
        out += "\n".join(refs) + "\n... \n"
    return out + tail


def _history_tokens(history: list[dict]) -> int:
    return sum(_ntok(str(m.get("content", ""))) for m in history)


def _scratchpad(goal: str, dropped: list[tuple[str, dict, str]], last_raw: str) -> str:
    files: list[str] = []

    def add(p: str) -> None:
        if p not in files:
            files.append(p)

    facts = []
    for name, args, res in dropped:
        for k, v in args.items():
            if isinstance(v, str) and ("path" in k or "file" in k):
                add(v)
        for m in _REF_RE.findall(res):
            add(m.rsplit(":", 1)[0])
        first = res.strip().replace("\n", " ")[:200]
        facts.append(f"- {name}({json.dumps(args, sort_keys=True, default=str)}) → {first}")
    parsed = extract_json(last_raw) if last_raw else None
    open_q = ""
    if isinstance(parsed, dict) and "question" in parsed:
        open_q = str(parsed["question"])
    return (
        "[orchestrator] Earlier tool rounds were compacted.\n"
        f"## Goal\n{_cut_tokens(goal, 300)}\n"
        f"## Files\n{chr(10).join('- ' + f for f in files)}\n"
        f"## Facts\n{chr(10).join(facts)}\n"
        f"## Open\n{open_q}"
    )


def _tool_fingerprint(tool_name: str, tool_args: dict) -> str:
    """Stable key for duplicate-call detection (arg key order must not matter)."""
    return f"{tool_name}\0{json.dumps(tool_args, sort_keys=True, default=str)}"


def _patch_outside(patch: Any, allowed: Collection[str]) -> list[str]:
    """Paths in a unified diff that are not in `allowed` (a non-string patch has none)."""
    from .tools.apply_patch import _paths_from_unified_diff

    if not isinstance(patch, str):
        return []
    return [p for p in _paths_from_unified_diff(patch) if p not in allowed]


def run_agent_loop(
    messages: list[dict],
    work_dir: Path,
    branch: str = "",
    task_id: str = "",
    max_rounds: int | None = None,
    model: str | None = None,
    tag: str = "agent",
    max_tokens: int = 8192,
    role: str | None = None,
    repo_map: str | None = None,
    tools: Collection[str] | None = None,
    patch_paths: Collection[str] | None = None,
) -> Any:
    """
    Run a tool-use loop over messages until the LLM produces final output or
    max_rounds is reached.

    `tools`: when set, calls to any other tool are not dispatched (the model gets an error).
    `patch_paths`: when set, apply_patch may only touch these repo-relative paths.

    Tool calls are identified by presence of a "tool" key in the parsed JSON.
    Any other parsed JSON dict is treated as the final output.
    """
    effective_max = max_rounds if max_rounds is not None else config.AGENT_MAX_ROUNDS
    history = list(messages)
    if repo_map and history and history[0].get("role") == "system":
        history[0] = {
            **history[0],
            "content": history[0]["content"] + "\n\nRepo map:\n" + repo_map,
        }
    else:
        repo_map = None  # not injected: let keyword-less repo_map calls run
    warn_streak = int(getattr(config, "AGENT_DUPLICATE_TOOL_STREAK_WARN", 3) or 3)
    abort_streak = int(getattr(config, "AGENT_DUPLICATE_TOOL_STREAK_ABORT", 8) or 8)
    if abort_streak <= warn_streak:
        abort_streak = warn_streak + 3
    dup_streak = 0
    last_fp: str | None = None
    base = len(history)
    meta: dict[int, tuple[str, dict, str]] = {}  # id(assistant msg) → (tool, args, result)
    dropped: list[tuple[str, dict, str]] = []
    pad_idx: int | None = None

    for round_num in range(1, effective_max + 1):
        log.info("  [%s] agent round %d/%d", tag, round_num, effective_max)
        toks = _history_tokens(history)
        log.info("  [%s] history tokens %d", tag, toks)
        keep = int(config.AGENT_KEEP_ROUNDS)
        if toks > config.AGENT_CONTEXT_BUDGET:
            rounds = [i for i in range(base, len(history)) if id(history[i]) in meta]
            drop = rounds[: max(len(rounds) - keep, 0)]
            if drop:
                gone = set(drop) | {i + 1 for i in drop}
                dropped.extend(meta[id(history[i])] for i in drop)
                goal = next((m["content"] for m in history if m.get("role") != "system"), "")
                last_raw = next(
                    (m["content"] for m in reversed(history) if m.get("role") == "assistant"), ""
                )
                pad = {"role": "user", "content": _scratchpad(str(goal), dropped, last_raw)}
                old_pad = pad_idx
                history = [m for i, m in enumerate(history) if i not in gone and i != old_pad]
                history.insert(base, pad)
                pad_idx = base
                log.info(
                    "  [%s] compacted %d rounds → scratchpad (%d tokens left)",
                    tag, len(drop), _history_tokens(history),
                )
        raw = ollama_chat(
            history,
            temperature=0.1,
            max_tokens=max_tokens,
            model=model,
            tag=tag,
            think=False,
            role=role,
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
                    ' For plan: final JSON must match the planner schema: "intent", "summary", '
                    '"targets" (list of {path, action, instructions}), optional '
                    '"context_chunks" (list of {path, chunk_index}). Use intent '
                    '"answer_question" for pure Q&A (targets may be []). '
                    "No markdown fences, no prose outside JSON strings."
                )
            elif tag == "ask":
                retry += (
                    ' For ask: final JSON must include "answer" (string) and optional "sources" '
                    "(list of objects with path and/or note) — no markdown fences around the whole "
                    "reply, no prose outside the JSON object."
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

            fp = _tool_fingerprint(tool_name, tool_args)
            if fp == last_fp:
                dup_streak += 1
            else:
                dup_streak = 1
                last_fp = fp

            if dup_streak >= abort_streak:
                log.warning(
                    "  [%s] aborting: same tool+args %dx in a row (limit %s) — %s",
                    tag,
                    dup_streak,
                    abort_streak,
                    tool_name,
                )
                history.append({"role": "assistant", "content": raw})
                history.append({
                    "role": "user",
                    "content": (
                        f"[orchestrator] Aborted after {dup_streak} identical calls to "
                        f"{tool_name!r} with the same arguments. You must output the final JSON "
                        "now (no more tools), or use different tool/args if the phase allows retry."
                    ),
                })
                return None

            if dup_streak >= warn_streak:
                log.warning(
                    "  [%s] duplicate tool streak %d (%s) — skipping re-execution, sending hint",
                    tag,
                    dup_streak,
                    tool_name,
                )
                result = (
                    f"[orchestrator] Duplicate call #{dup_streak}: {tool_name} with the same args "
                    "was already run; the full tool output is in your conversation history above. "
                    "Do not repeat this exact call. Use other tools, different paths/args, or "
                    "respond with the final JSON for this phase only."
                )
            elif tools is not None and tool_name not in tools:
                result = (
                    f"Error: tool {tool_name!r} is not allowed here. "
                    f"Allowed tools: {', '.join(sorted(tools))}"
                )
            elif tool_name == "apply_patch" and patch_paths is not None and (
                bad := _patch_outside(tool_args.get("patch"), patch_paths)
            ):
                result = (
                    f"Error: patch touches {', '.join(bad)}; "
                    f"only these files may be edited: {', '.join(sorted(patch_paths))}"
                )
            elif tool_name == "repo_map" and repo_map and not tool_args.get("keyword"):
                result = "[orchestrator] repo map already in system message"
            else:
                result = execute_tool(tool_name, tool_args, work_dir, branch, task_id)
            log.info("Tool call: %s(%s)", tool_name, json.dumps(tool_args))
            log.info("Tool result: %s", result[:200])
            result = _cap_output(result, int(config.AGENT_TOOL_OUTPUT_TOKENS))

            amsg = {"role": "assistant", "content": raw}
            meta[id(amsg)] = (tool_name, tool_args, result)
            history.append(amsg)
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
    log.info("ReAct loop finished after %d rounds", round_num)
    return None
