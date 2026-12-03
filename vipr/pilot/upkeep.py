# ruff: noqa: E501
"""Todo upkeep: port of the bash tidy and reorder scripts (claude-workflow/skills/autopilot).

Same files under .autopilot/, same output lines, same edge cases. Each helper takes the project root; none reads the process cwd.

Board ops (one JSON object per line of .autopilot/commands/edits.jsonl, applied by reorder()):
  {"op":"move","id":"#3","before":"#1","base":"<sha1[:12] of todo.md>"}   item; before "" or missing = move to the end
  {"op":"move","id":"#1c","before":"#1b"}                                  step within one item ("#11577 b5" also accepted)
  {"op":"skip","id":"#2a"}   {"op":"retry","id":"#1b"}                      step -> [-] / back to [ ] (only from [~] or [ ])
  {"op":"note","text":"..."}                                               appended under ## Inbox (max 500 chars)
Rejected ops are logged with a reason; every op gets one line in .autopilot/edits-result.jsonl.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from .todo import _ITEM_HDR, _ITEM_NUM, _STEP_A, _STEP_B

_NUMBERED = re.compile(r"^[0-9]+[a-z]*\. \[.\] ")
_NUM_OPEN = re.compile(r"^[0-9]+[a-z]*\. \[[ ~]\]")
_NUM_DONE = re.compile(r"^[0-9]+[a-z]*\. \[x\]")
_DONE_ON = re.compile(r"done ([0-9]{4})-([0-9]{2})-([0-9]{2})")
_SID = re.compile(r"#([0-9]+) ?([a-z][0-9]*)")  # step id: #11577b5 or "#11577 b5"


def _item(line: str) -> str:
    m = _ITEM_NUM.match(line) or _ITEM_HDR.match(line)
    return m.group(1) if m else ""


def _step(line: str) -> tuple[str, str] | None:
    """(letter, status) of a step line, either form."""
    m = _STEP_A.match(line)
    if m:
        return m.group(1), m.group(2)
    m = _STEP_B.match(line)
    return (m.group(2), m.group(1)) if m else None


def _lines(text: str) -> list[str]:
    ls = text.split("\n")
    if ls and ls[-1] == "":
        ls.pop()
    return ls


def _join(ls: list[str]) -> str:
    return "".join(x + "\n" for x in ls)


def _blank(line: str) -> bool:
    return not re.search(r"[^ \t]", line)


def _day(y: str, m: str, d: str) -> int | None:
    # shortcut: an impossible date (2026-13-45) is skipped, awk's mktime would normalize it; upgrade if such dates show up
    try:
        return datetime.date(int(y), int(m), int(d)).toordinal()
    except ValueError:
        return None


def _in_changelog(root: Path, id_: str) -> bool:
    cl = root / "CHANGELOG.md"
    if not cl.is_file():
        return False
    rx = re.compile(re.escape(id_) + r"([^0-9]|$)")
    return any(rx.search(ln) for ln in cl.read_text(errors="replace").split("\n"))


def tidy(root: Path, today: str | None = None) -> str:
    """Tidy todo.md, no LLM: (1) all steps done/skipped but parent open -> [x]; (2) [x] items done >3 days ago and in
    CHANGELOG.md -> todo.done.md; (3) renumber "N." of items in ## Plan 1..n. Writes todo.md, appends todo.done.md and
    .autopilot/tidy.log. Returns "<n> changes"."""
    todo = root / "todo.md"
    if not todo.is_file():
        return "0 changes"
    today = today or os.environ.get("TIDY_TODAY") or datetime.date.today().isoformat()  # noqa: DTZ011
    ty, tm, td = today.split("-")
    t0 = _day(ty, tm, td) or 0
    L = _lines(todo.read_text(errors="replace"))
    n = len(L)
    starts = [i for i in range(n) if _item(L[i])]
    ends, mv = [], set()
    ch = 0
    for b, s in enumerate(starts):
        e = s
        while e + 1 < n and not _item(L[e + 1]) and not L[e + 1].startswith("## "):
            e += 1
        ends.append(e)
        num = bool(_NUMBERED.match(L[s]))
        ns, open_, newest = 0, False, 0
        for j in range(s, e + 1):
            st = _step(L[j]) if j > s else None
            if st:
                ns += 1
                if not (st[1] in ("x", "-") or (st[1] == "~" and "skipped" in L[j])):
                    open_ = True
            for m in _DONE_ON.finditer(L[j]):
                d = _day(*m.groups())
                if d is not None and d > newest:
                    newest = d
        if num and ns > 0 and not open_ and _NUM_OPEN.match(L[s]):
            L[s] = re.sub(r"\[[ ~]\]", "[x]", L[s], count=1)
            ch += 1
        if num and _NUM_DONE.match(L[s]) and newest > 0 and t0 - newest > 3 and _in_changelog(root, _item(L[s])):
            mv.add(b)
            ch += 1
    out, moved = [], []
    plan, c, b, i = False, 0, 0, 0
    while i < n:
        if L[i].startswith("## "):
            plan = L[i].startswith("## Plan")
        while b < len(starts) and starts[b] < i:
            b += 1
        if b < len(starts) and starts[b] == i and b in mv:
            moved.extend(L[i : ends[b] + 1])
            i = ends[b] + 1
            continue
        if plan and b < len(starts) and starts[b] == i and _NUMBERED.match(L[i]):
            o = L[i]
            c += 1
            L[i] = re.sub(r"^[0-9]+[a-z]*\.", f"{c}.", L[i], count=1)
            if L[i] != o:
                ch += 1
        out.append(L[i])
        i += 1
    if ch > 0:
        if moved:
            with (root / "todo.done.md").open("a") as f:
                f.write(_join(moved))
        _replace(todo, _join(out))
        a = root / ".autopilot"
        a.mkdir(exist_ok=True)
        with (a / "tidy.log").open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} tidy: {ch} changes\n")
    return f"{ch} changes"


def _replace(path: Path, text: str) -> None:
    """temp file in the same dir, mode of the original, then rename over it."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".todo.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        shutil.copymode(path, tmp)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class _Reject(Exception):
    pass


def _move(L: list[str], mode: str, id_: str, before: str, num: str, stale: bool) -> list[str]:
    n = len(L)
    key = (lambda s: _item(s)) if mode == "item" else (lambda s: (_step(s) or ("", ""))[0])
    isb = (lambda s: bool(_item(s))) if mode == "item" else (lambda s: _step(s) is not None)
    lo, hi = 0, n - 1
    if mode == "step":
        lo = -1
        for i in range(n):
            if _item(L[i]) and _item(L[i])[1:] == num:
                lo = i + 1
                break
        if lo < 0:
            raise _Reject("id not found")
        hi = lo
        while hi < n and not _item(L[hi]) and not L[hi].startswith("## "):
            hi += 1
        hi -= 1
    s, k, en, tb, ee = [], [], [], [], []
    for i in range(lo, hi + 1):
        if isb(L[i]):
            s.append(i)
            k.append(key(L[i]))
    for b in range(len(s)):
        e = s[b]
        while e + 1 <= hi and not (isb(L[e + 1]) or (mode == "item" and L[e + 1].startswith("## "))):
            e += 1
        be = e
        while be > s[b] and _blank(L[be]):
            be -= 1
        en.append(be)
        tb.append(e - be)
        ee.append(e)
    a = t = None
    for b in range(len(s)):
        if k[b] == id_:
            a = b
        if k[b] == before:
            t = b
    if a is None:
        raise _Reject("id not found")
    if before == "":
        p = [b for b in range(len(s)) if b != a] + [a]
    else:
        if t is None:
            raise _Reject("stale base: before target gone" if stale else "before not found")
        p = []
        for b in range(len(s)):
            if b == a:
                continue
            if b == t:
                p.append(a)
            p.append(b)
        if a == t:
            p = list(range(len(s)))
    pos = {s[b]: b for b in range(len(s))}
    out, c, i = [], 0, 0
    while i < n:
        if i in pos:
            b = pos[i]
            q = p[b]
            for j in range(s[q], en[q] + 1):
                ln = L[j]
                if mode == "item" and j == s[q]:
                    c += 1
                    ln = re.sub(r"^[0-9]+", str(c), ln, count=1)
                out.append(ln)
            out.extend([""] * tb[b])
            i = ee[b] + 1
        else:
            out.append(L[i])
            i += 1
    return out


def _step_edit(L: list[str], num: str, letter: str, act: str) -> list[str]:
    cur, done, bad, out = "", False, "", []
    for ln in L:
        if _item(ln):
            cur = _item(ln)[1:]
        elif cur == num and not done and _step(ln):
            let, st = _step(ln)  # type: ignore[misc]
            if let == letter:
                p = ln.index("[") + 1  # first "[" is the status box in both forms
                done = True
                pre, post = ln[:p], ln[p + 1 :]
                if act == "skip":
                    ln = pre + "-" + post
                else:
                    if st not in ("~", " "):
                        bad = f"step not retryable ([{st}])"
                    post = re.sub(r" *; *failed review[^;)]*\)", ")", post)
                    post = re.sub(r" *\( *failed review[^;)]*\)", "", post)
                    post = re.sub(r" *; *failed review", "", post)
                    post = re.sub(r" *failed review\.?$", "", post, count=1)
                    ln = pre + " " + post
        out.append(ln)
    if not done:
        raise _Reject("id not found")
    if bad:
        raise _Reject(bad)
    return out


def _note(L: list[str], line: str) -> list[str]:
    n = len(L)
    ib = next((i for i in range(n) if L[i] == "## Inbox"), None)
    if ib is not None:
        j = ib + 1
        while j < n and not L[j].startswith("## "):
            j += 1
        j -= 1
        while j > ib and _blank(L[j]):
            j -= 1
        return [*L[: j + 1], line, *L[j + 1 :]]
    rv = next((i for i in range(n) if L[i] == "## Review"), n)
    out = L[:rv]
    if rv > 0 and not _blank(L[rv - 1]):
        out.append("")
    return [*out, "## Inbox", "", line, "", *L[rv:]]


def _s(v: object) -> str:
    """jq -r '.x // ""'."""
    return "" if v is None or v is False else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def _apply(todo: Path, op: object, today: str) -> None:
    """Apply one op to todo.md; raise _Reject(why)."""
    if not isinstance(op, dict):
        raise _Reject("unknown op")
    kind, id_, before, base = (_s(op.get(k)) for k in ("op", "id", "before", "base"))
    L = _lines(todo.read_text(errors="replace"))
    if kind == "move":
        stale = bool(base) and base != hashlib.sha1(todo.read_bytes()).hexdigest()[:12]
        mi, mb = re.fullmatch(r"#([0-9]+)", id_), re.fullmatch(r"#[0-9]+", before)
        si, sb = _SID.fullmatch(id_), _SID.fullmatch(before)
        if mi and (not before or mb):
            new = _move(L, "item", id_, before, "", stale)
        elif si and (not before or sb):
            n1, l1 = si.groups()
            n2, l2 = sb.groups() if before and sb else (n1, "")
            if n1 != n2:
                raise _Reject("cross-item step move")
            new = _move(L, "step", l1, l2, n1, stale)
        else:
            raise _Reject("bad id/before")
    elif kind in ("skip", "retry"):
        m = _SID.fullmatch(id_)
        if not m:
            raise _Reject("bad id")
        new = _step_edit(L, m.group(1), m.group(2), kind)
    elif kind == "note":
        txt = _s(op.get("text"))
        if not txt:
            raise _Reject("empty note")
        if len(txt) > 500:
            raise _Reject("note too long")
        new = _note(L, f"- {txt.replace(chr(10), ' ')} (board, {today})")
    else:
        raise _Reject("unknown op")
    _replace(todo, _join(new))


def reorder(root: Path, today: str | None = None) -> str:
    """Apply board edits (.autopilot/commands/edits.jsonl) to todo.md, no LLM. Appends one result line per op to
    .autopilot/edits-result.jsonl, truncates edits.jsonl. Returns "N applied, M rejected". Ops: see the module docstring."""
    a = root / ".autopilot"
    e, r, todo = a / "commands" / "edits.jsonl", a / "edits-result.jsonl", root / "todo.md"
    if not e.is_file() or e.stat().st_size == 0 or not todo.is_file():
        return "0 applied, 0 rejected"
    today = today or datetime.date.today().isoformat()  # noqa: DTZ011
    ap = rj = 0
    for raw in e.read_text(errors="replace").split("\n"):
        if not raw.strip():
            continue
        why = ""
        try:
            op = json.loads(raw)
        except ValueError:
            op, why = {"raw": raw}, "invalid json"
        if not why:
            try:
                _apply(todo, op, today)
            except _Reject as x:
                why = str(x)
        if not isinstance(op, dict):  # shortcut: jq cannot add status to a non-object line; log it as {"raw":...}, upgrade if it matters
            op = {"raw": raw}
        ap, rj = (ap + 1, rj) if not why else (ap, rj + 1)
        row = {**op, "status": "rejected" if why else "applied", "why": why, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        with r.open("a") as f:
            f.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
    e.write_text("")
    return f"{ap} applied, {rj} rejected"
