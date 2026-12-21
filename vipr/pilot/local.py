"""Run one pilot step with a local model: ReAct edit loop, then the project's checks.

Records the run in harness.db so routing and exemplars improve. On failure only the step's
own files are restored; nothing else in the tree is touched."""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

from orchestrator import config, executor
from orchestrator.agent_loop import run_agent_loop
from orchestrator.harness import knowledge, store
from orchestrator.tools import build_tools_prompt

log = logging.getLogger(__name__)
TOOLS = ["repo_map", "search_file", "search_repo", "get_chunk_text", "get_code", "get_function",
         "get_lines", "apply_patch"]  # fmt: skip
_LINES = re.compile(r":\d[\d,-]*$")
_SYSTEM = (
    "You implement one small change in a git repository. Edit ONLY these files: {files}.\n"
    "Change files with apply_patch (unified diff). When done, output the final JSON "
    '{{"done": true, "summary": "..."}}.\n\n{tools}'
)


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    return r.stdout


def _status(root: Path) -> dict[str, str]:
    """{path: porcelain code} for the whole tree, untracked files listed individually."""
    out = _git(root, "status", "--porcelain", "-uall", "-z")
    ents, res = out.split("\0"), {}
    i = 0
    while i < len(ents):
        e = ents[i]
        i += 1
        if len(e) < 4:
            continue
        if e[0] in "RC":
            i += 1  # skip the rename source
        res[e[3:]] = e[:2]
    return res


def _fail(problems: list[str]) -> dict:
    return {"ok": False, "problems": problems}


def _diff(root: Path, files: list[str], created: set[str]) -> str:
    tracked = [f for f in files if f not in created]
    parts = [_git(root, "diff", "--", *tracked)] if tracked else []
    for f in sorted(created):
        parts.append(_git(root, "diff", "--no-index", "--", "/dev/null", f))
    return "".join(parts)


def _checks(root: Path) -> list[dict]:
    return (config.load_config_file([root]).get("cycle") or {}).get("tools") or []


def run_local(root: Path, step, kind: str, model: str, db: str | None = None, embed=None) -> dict:
    """`{"ok": True, "diff": …}` or `{"ok": False, "problems": […]}`.

    Refuses (nothing run, nothing recorded) when `step.files` is empty, escapes `root`, is dirty or
    untracked-but-existing, or the project configures no `[cycle].tools`."""
    root = Path(root).resolve()
    files: list[str] = []
    for f in step.files or []:
        f = _LINES.sub("", f)  # "README.md:29-40" names README.md
        p = (root / f).resolve()
        if not p.is_relative_to(root) or p == root:
            return _fail([f"refused: {f} is outside the project root"])
        if (rel := p.relative_to(root).as_posix()) not in files:
            files.append(rel)
    if not files:
        return _fail(["refused: step lists no files"])
    before = _status(root)
    busy = [f for f in files if f in before or any(k.startswith(f + "/") for k in before)]
    if busy:
        return _fail([f"refused: not clean in git: {', '.join(busy)}"])
    tools = _checks(root)
    if not tools:
        return _fail(["refused: no [cycle].tools in .vipr.toml, so the result cannot be checked"])

    task_id, name = f"{root.name}:{step.id}", model.removeprefix("local:")
    items, held = knowledge.search(kind, step.text, scope=root.name, embed=embed, db=db,
                                   task_id=task_id)  # fmt: skip
    block = knowledge.format_block(items)
    system = _SYSTEM.format(files=", ".join(files), tools=build_tools_prompt(TOOLS))
    prompt = f"{block}\n\n{step.text}" if block else step.text
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]

    problems: list[str] = []
    try:
        final = run_agent_loop(msgs, root, task_id=task_id, model=name, tag="local-step",
                               role="implement", tools=TOOLS, patch_paths=files)  # fmt: skip
        if not isinstance(final, dict):
            problems.append("agent produced no final answer")
    except Exception as e:  # a model/network error is a failed run, not a crash
        problems.append(f"agent error: {e}")
    after = _status(root)
    new = {p for p in after if p not in before}
    stray = sorted(p for p in new if p not in files and after[p] != "??")
    stray += sorted(p for p in before if p not in files and after.get(p) != before[p])
    if stray:
        problems.append(f"changed files outside the step: {', '.join(stray)}")
    if not problems:
        for r in executor.run_tools(tools, root, "", task_id):
            if r["exit_code"] != 0:
                tail = (r["stdout"] + r["stderr"]).strip()[-500:]
                problems.append(f"{r['name']}: {tail}")
    created = {p for p in new if p in files and after[p] == "??"}
    ok = not problems
    diff = _diff(root, files, created) if ok else ""
    if ok and not diff.strip():
        ok, problems = False, ["no change made"]
    if not ok:
        tracked = [f for f in files if f not in created and f in after]
        if tracked:
            _git(root, "checkout", "--", *tracked)
        for f in created:
            (root / f).unlink(missing_ok=True)
    job = SimpleNamespace(task_id=task_id, kind=kind, attempt=0, arm=None, learn=ok,
                          scope=root.name, prompt=step.text)  # fmt: skip
    call = {"model": name, "outcome": "ok" if ok else "failed"}
    store.record_calls(db, job, f"local:{task_id}", [call], output=diff or None,
                       knowledge_ids=[i["id"] for i in items], held_out=held)  # fmt: skip
    store.record_outcome(db, task_id, 0, ok, problems, embed)
    return {"ok": True, "diff": diff} if ok else _fail(problems)
