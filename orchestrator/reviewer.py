import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config
from .executor import filter_linter_output_to_touched, run_tools
from .llm import (
    _log_thinking,
    _parse_plain_review,
    classify_diff,
    doc_retrieve,
    extract_json,
    ollama_chat,
    ollama_chat_json,
    preview_unparsed_response,
)
from .review_planner import _path, change_type_addenda
from .static_analysis import static_block
from .triage import format_triage, triage_diff
from .vipr_state import similar_findings, store_findings

log = logging.getLogger(__name__)


def _precedents_on(cfg: dict) -> bool:
    return bool(((cfg or {}).get("review") or {}).get("precedents"))


def _security_votes(cfg: dict) -> int:
    try:
        return max(1, int(((cfg or {}).get("review") or {}).get("security_votes") or 1))
    except (TypeError, ValueError):
        return 1


def _item_key(item) -> str:
    # shortcut: exact match after case/whitespace normalisation; upgrade to fuzzy/embedding match
    text = item if isinstance(item, str) else json.dumps(item, sort_keys=True)
    return " ".join(text.lower().split())


def precedents_block(cfg: dict, diff: str) -> str:
    """[review] precedents = true: similar past findings from `.vipr/files.db`, else ''."""
    if not _precedents_on(cfg):
        return ""
    found = similar_findings(config.WORK_DIR, diff[:2000])
    if not found:
        return ""
    return "\n\nHistorical precedents (similar findings in earlier reviews):\n" + "".join(
        f"- {t}\n" for t in found
    )

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "perspective": {"type": "string"},
        "role": {"type": "string"},
        "score": {"type": "number"},
        "verdict": {"type": "string", "enum": ["approve", "request_changes"]},
        "summary": {"type": "string"},
        "action_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "line": {"type": ["number", "null"]},
                    "problem": {"type": "string"},
                    "fix": {"type": "string"},
                },
                "required": ["problem", "fix"],
            },
        },
    },
    "required": ["score", "verdict", "action_items"],
}

SYNTH_SCHEMA = {
    "type": "object",
    "properties": {
        "action_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"problem": {"type": "string"}, "fix": {"type": "string"}},
                "required": ["problem", "fix"],
            },
        },
        "tradeoffs": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["action_items", "tradeoffs"],
}

RUBRIC = ("correctness", "security", "maintainability", "test_coverage")
_DEFAULT_WEIGHTS = dict.fromkeys(RUBRIC, 1.0)
# per-perspective rubric weights; unlisted perspectives use _DEFAULT_WEIGHTS
SCORE_WEIGHTS: dict[str, dict[str, float]] = {
    "security": {"correctness": 1, "security": 3, "maintainability": 0.5, "test_coverage": 0.5},
    "qa": {"correctness": 2, "security": 0.5, "maintainability": 0.5, "test_coverage": 3},
    "code_quality": {"correctness": 1, "security": 0.5, "maintainability": 3, "test_coverage": 1},
}
SCORES_PROMPT = (
    '\nAlso include "scores": {"correctness": 0-3, "security": 0-3, '
    '"maintainability": 0-3, "test_coverage": 0-3} (integers, 3 = best).'
)


def _capped_repo_map() -> str:
    from .index import _encoding
    from .repo_map import build_repo_map

    enc = _encoding()
    toks = enc.encode(build_repo_map(config.WORK_DIR))
    limit = int(config.AGENT_REPO_MAP_TOKENS)
    return enc.decode(toks[:limit])


def scores_total(scores, perspective_name: str) -> float | None:
    """Weighted rubric total, or None when scores are missing or malformed."""
    if not isinstance(scores, dict):
        return None
    w = SCORE_WEIGHTS.get(perspective_name, _DEFAULT_WEIGHTS)
    try:
        return sum(float(scores[k]) * w[k] for k in RUBRIC)
    except (KeyError, TypeError, ValueError):
        return None


def run_review(
    diff: str, task: dict, perspective: dict, cycle: int, cfg: dict,
    review_plan: dict | None = None, triage: str = "", _temperature: float = 0.3,
) -> dict:
    n = _security_votes(cfg) if perspective["name"] == "security" else 1
    if n > 1:
        # self-consistency: N runs at 0.7, keep action items present in a majority of runs
        review = {**(cfg.get("review") or {}), "security_votes": 1, "precedents": False}
        inner = {**cfg, "review": review}
        runs = [
            run_review(diff, task, perspective, cycle, inner, review_plan, triage, _temperature=0.7)
            for _ in range(n)
        ]
        keys = [{_item_key(i) for i in r.get("action_items") or []} for r in runs]
        seen: set[str] = set()
        kept = []
        for r in runs:
            for i in r.get("action_items") or []:
                k = _item_key(i)
                if k not in seen and sum(k in ks for ks in keys) > n // 2:
                    seen.add(k)
                    kept.append(i)
        result = runs[0]
        result["action_items"] = kept
        if _precedents_on(cfg):
            store_findings(
                config.WORK_DIR, perspective["name"],
                [i if isinstance(i, str) else json.dumps(i) for i in kept],
            )
        return result
    system =config.REVIEW_SYSTEM.format(
        role=perspective["role"], name=perspective["name"], focus=perspective["focus"]
    ) + SCORES_PROMPT
    priority_str = ""
    if review_plan:
        notes = review_plan.get("focus_notes")
        # planner may emit one string or a per-perspective dict
        note = notes.get(perspective["name"]) if isinstance(notes, dict) else notes
        if note:
            system += f"\n\nPlanner focus note: {note}"
        system += change_type_addenda(review_plan)
        files = review_plan.get("priority_files") or []
        if files:
            priority_str = "Priority files (review these first):\n" + "\n".join(
                f"- {_path(f)}" for f in files
            ) + "\n\n"
    priority_str += format_triage(triage)
    sep = "─" * 60
    doc_ctx = doc_retrieve(f"{perspective['focus']}\n{task['title']}")
    arch_note = (
        f"PROJECT ARCHITECTURE (verify the diff conforms to this):\n{doc_ctx}\n\n{sep}\n\n"
        if doc_ctx
        else ""
    )

    tools = perspective.get("tools", [])
    tool_results = []
    if tools:
        branch = cfg.get("branch", "")
        tool_results = run_tools(tools, config.WORK_DIR, branch, task["id"], timeout=60)

    tool_output_str = ""
    if tool_results:
        tool_output_str = "\n\nTOOL RESULTS:\n"
        for tr in tool_results:
            tool_output_str += f"\n### {tr['name']} ({tr['status']})\n"
            if tr["stdout"]:
                tool_output_str += f"```stdout\n{tr['stdout']}\n```\n"
            if tr["stderr"]:
                tool_output_str += f"```stderr\n{tr['stderr']}\n```\n"

    # Cycle-level tools ran once before reviews — hard ground truth, not opinion
    cycle_tool_results = cfg.get("cycle_tool_results", [])
    cycle_touched_py = cfg.get("cycle_touched_py") or []
    cycle_tool_str = ""
    if cycle_tool_results:
        cycle_tool_str = (
            "\n\nCYCLE TOOL RESULTS (executed before this review — treat as ground truth):\n"
        )
        for tr in cycle_tool_results:
            icon = "✅" if tr["exit_code"] == 0 else "❌"
            cycle_tool_str += f"\n{icon} **{tr['name']}** (exit {tr['exit_code']})\n"
            out = tr.get("stdout") or ""
            if (
                cycle_touched_py
                and tr.get("exit_code")
                and "lint" in (tr.get("name") or "").lower()
                and out.strip()
            ):
                out = filter_linter_output_to_touched(out, cycle_touched_py)
                if not out.strip():
                    out = (
                        "(Lint reported issues only in files not edited this cycle — "
                        "omitted here; do not request fixes there unless the task says so.)"
                    )
            if out.strip():
                cycle_tool_str += f"```\n{out}\n```\n"
            if tr.get("stderr"):
                cycle_tool_str += f"```stderr\n{tr['stderr']}\n```\n"

    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"{arch_note}"
                f"You are reviewing as: {perspective['role']}\n"
                f"Your focus area: {perspective['focus']}\n\n"
                f"Task being implemented: {task['title']}\n"
                f"{task.get('description', '')}\n\n"
                f"{priority_str}"
                f"Full diff (cycle {cycle}):\n{diff[:14000]}"
                f"{cycle_tool_str}"
                f"{tool_output_str}"
                f"{static_block(cfg, diff)}"
                f"{precedents_block(cfg, diff)}"
            ),
        },
    ]

    ctx_parts = [
        f"task.title [{len(task['title'])}]",
        f"task.description [{len(task.get('description', ''))}]",
        f"diff [{min(len(diff), 14000)}]",
    ]
    if doc_ctx:
        ctx_parts.append(f"architecture [{len(doc_ctx)}]")
    if tool_results:
        ctx_parts.append(f"tools [{len(tool_results)}]")
    if cycle_tool_results:
        ctx_parts.append(f"cycle_tools [{len(cycle_tool_results)}]")
    log.info("  [%s] Context: %s", perspective["name"], ", ".join(ctx_parts))

    if config.AGENT_TOOLS_ENABLED:
        from .agent_loop import run_agent_loop
        from .tools import REVIEW_TOOLS, build_tools_prompt
        review_system = (
            system
            + "\n\nUse tools to look up specific code before writing your review.\n\n"
            + build_tools_prompt(REVIEW_TOOLS)
        )
        agent_messages = [
            {"role": "system", "content": review_system},
            messages[1],
        ]
        result = run_agent_loop(
            agent_messages,
            work_dir=config.WORK_DIR,
            branch=cfg.get("branch", ""),
            task_id=task["id"],
            tag=perspective["name"],
            role="review",
            repo_map=_capped_repo_map(),
        )
        if result is None:
            result = _parse_plain_review("", perspective)
    else:
        _tag = f"review:{perspective['name']}"
        raw = ollama_chat(
            messages,
            temperature=_temperature,
            max_tokens=2048,
            tag=_tag,
            think=False,
            role="review",
            schema=REVIEW_SCHEMA,
        )
        _log_thinking(raw, tag=perspective["name"])
        result = extract_json(raw or "")

        if result is None and raw and raw.strip():
            log.warning(
                "Review [%s] did not parse as JSON — retrying\npreview:\n%s",
                perspective["name"],
                preview_unparsed_response(raw, max_chars=2500),
            )
            retry_messages = [
                *messages,
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "Reply with ONLY the JSON object. Start with { end with }.",
                },
            ]
            raw2 = ollama_chat(
                retry_messages,
                temperature=0.0,
                max_tokens=2048,
                tag=_tag,
                think=False,
                role="review",
                schema=REVIEW_SCHEMA,
            )
            _log_thinking(raw2, tag=perspective["name"])
            result = extract_json(raw2 or "")

            if result is None:
                best_raw = raw2 if (raw2 and raw2.strip()) else raw
                log.warning(
                    "Review [%s] parse failed after retry — extracting from plain text\n"
                    "preview:\n%s",
                    perspective["name"],
                    preview_unparsed_response(best_raw, max_chars=2500),
                )
                result = _parse_plain_review(best_raw, perspective)

    if not result:
        log.warning("Review [%s] — empty response, recording as no findings", perspective["name"])
        result = {
            "perspective": perspective["name"],
            "score": 0,
            "action_items": [],
            "verdict": "approve",
            "summary": "empty response — no findings recorded",
        }

    # Models often put the human role (e.g. "API/UX Designer") in "perspective" — force the
    # stable id so downstream paths (review_*.json) never treat "/" as a directory separator.
    if isinstance(result, dict):
        result["perspective"] = perspective["name"]

    result["role"] = perspective["role"]
    total = scores_total(result.get("scores"), perspective["name"])
    if total is not None:
        result["scores_total"] = total
    result["tool_results"] = tool_results
    if _precedents_on(cfg):
        store_findings(
            config.WORK_DIR,
            perspective["name"],
            [i if isinstance(i, str) else json.dumps(i) for i in result.get("action_items") or []],
        )
    return result


def synthesize_reviews(reviews: list[dict]) -> dict:
    """Merge reviews into one ranked action list; contradictions become tradeoffs.

    Returns {"action_items": [{"problem","fix"}], "tradeoffs": [str]}; {} on any error.
    """
    try:
        findings = [
            {
                "reviewer": r.get("role", r.get("perspective")),
                "action_items": r.get("action_items", []),
            }
            for r in reviews
            if r.get("verdict") != "approve" and r.get("action_items")
        ]
        if not findings:
            return {}
        system = (
            "You merge code-review findings from several reviewers. Merge duplicates, rank by "
            "importance (most important first). If two findings contradict, do NOT list both as "
            "actions: write one trade-off note instead.\n"
            'Reply ONLY with JSON: {"action_items": [{"problem": str, "fix": str}], '
            '"tradeoffs": [str]}.'
        )
        res = ollama_chat_json(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(findings)},
            ],
            temperature=0.1,
            max_tokens=2048,
            tag="synthesize",
            schema=SYNTH_SCHEMA,
        )
        items = res.get("action_items") if isinstance(res, dict) else None
        if not isinstance(items, list):
            return {}
        tradeoffs = res.get("tradeoffs")
        return {
            "action_items": items,
            "tradeoffs": [str(t) for t in tradeoffs] if isinstance(tradeoffs, list) else [],
        }
    except Exception as e:
        log.warning("[synthesize] %s — using raw reviews", e)
        return {}


def run_all_reviews(
    diff: str, task: dict, cycle: int, cfg: dict, review_plan: dict | None = None
) -> list[dict]:
    reviews = _run_all_reviews(diff, task, cycle, cfg, review_plan)
    if ((cfg or {}).get("review") or {}).get("synthesize") is True and reviews:
        syn = synthesize_reviews(reviews)
        if syn:  # attached to the first review; fix pass prefers it
            reviews[0] = {**reviews[0], "synthesis": syn}
    return reviews


CHUNK_LINES = 500


def split_diff(diff: str, max_lines: int = CHUNK_LINES) -> list[str]:
    """One chunk per file (split at `diff --git`) when the diff exceeds max_lines."""
    if diff.count("\n") + 1 <= max_lines:
        return [diff]
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    return [p for p in parts if p.strip()] or [diff]


def _merge_chunk_reviews(per_chunk: list[list[dict]]) -> list[dict]:
    """Union per perspective: all action items/comments, lowest score (and its verdict)."""
    by_name: dict[str, list[dict]] = {}
    for reviews in per_chunk:
        for r in reviews:
            by_name.setdefault(r.get("perspective", ""), []).append(r)
    merged = []
    for rs in by_name.values():
        def _score(r):
            try:
                return float(r.get("score"))
            except (TypeError, ValueError):
                return 0.0

        worst = min(rs, key=_score)
        out = dict(worst)
        for key in ("action_items", "comments"):
            if any(key in r for r in rs):
                out[key] = [x for r in rs for x in (r.get(key) or [])]
        merged.append(out)
    return merged


def _run_all_reviews(
    diff: str, task: dict, cycle: int, cfg: dict, review_plan: dict | None = None
) -> list[dict]:
    chunks = split_diff(diff)
    if len(chunks) == 1:
        return _run_chunk_reviews(diff, task, cycle, cfg, review_plan)
    log.info("Large diff: reviewing %d per-file chunks", len(chunks))
    return _merge_chunk_reviews(
        [_run_chunk_reviews(c, task, cycle, cfg, review_plan) for c in chunks]
    )


def _run_chunk_reviews(
    diff: str, task: dict, cycle: int, cfg: dict, review_plan: dict | None = None
) -> list[dict]:
    perspectives = classify_diff(diff)
    extra: dict = {}
    if review_plan:
        wanted = set(review_plan.get("perspectives") or [])
        chosen = [p for p in perspectives if p["name"] in wanted]
        if chosen:  # empty/unknown plan → keep all rather than review nothing
            perspectives = chosen
        extra = {"review_plan": review_plan}
    tri = triage_diff(diff, cfg)  # None = off/error → today's behaviour
    if tri is not None:
        if tri:
            extra["triage"] = tri
        else:  # nothing suspicious → skip the broad perspectives (keep at least one)
            kept = [p for p in perspectives if p["name"] not in ("generic", "design")]
            perspectives = kept or perspectives
    if len(perspectives) <= 1:
        r = run_review(diff, task, perspectives[0], cycle, cfg, **extra)
        log.info(
            "  [%s] score=%s/10  verdict=%s",
            perspectives[0]["name"], r.get("score"), r.get("verdict"),
        )
        return [r]

    log.info("Running %d reviewers in parallel...", len(perspectives))
    reviews: list[dict] = [{}] * len(perspectives)
    with ThreadPoolExecutor(max_workers=len(perspectives)) as executor:
        future_to_idx = {
            executor.submit(run_review, diff, task, p, cycle, cfg, **extra): (i, p)
            for i, p in enumerate(perspectives)
        }
        for future in as_completed(future_to_idx):
            i, p = future_to_idx[future]
            r = future.result()
            log.info("  [%s] score=%s/10  verdict=%s", p["name"], r.get("score"), r.get("verdict"))
            reviews[i] = r
    return reviews
