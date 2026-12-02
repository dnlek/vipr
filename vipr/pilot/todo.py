"""todo.md parser: port of claude-workflow/skills/autopilot/todo.awk plus the Files:
inference in sched.sh."""

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Step:
    id: str  # "#28 a"
    name: str
    status: str  # "x" | " " | "~" | "-"
    needs: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    text: str = ""  # whole block: first line after the status, plus indented continuation lines
    precond: str = ""  # short snippet when the step waits on a precondition, else ""


@dataclass
class Item:
    id: int
    title: str
    steps: list[Step] = field(default_factory=list)


_STEP_A = re.compile(r"^[ \t]*([a-z][0-9]*)\. \[(.)\] (.*)$")
_STEP_B = re.compile(r"^[ \t]*- \[(.)\] \*\*([a-z][0-9]*)\. (.*)$")
_ITEM_NUM = re.compile(r"^[0-9]+[a-z]*\. \[.\] \*\*(#[0-9]+)")
_ITEM_HDR = re.compile(r"^##+ [^#]*(#[0-9]+)")
_NEEDS = re.compile(r"needs [^;)]*")
_NEEDS_TOKEN = re.compile("^[a-z][0-9]*((\u2013|-)[a-z][0-9]*)?$")
_PRECOND = re.compile(
    r"top[- ]?ups?|tops up|precondition|first, stop if|stop if (lower|less|below|not)"
    r"|only (after|once|when)|requires? "
)
_APPROVED = re.compile(r"approved [^:;)]*: [^;)]*")


def _needs(tx: str, seen: set[str]) -> tuple[list[str], str]:
    """(letters, free text): letters from "needs <list>", else [] and the free text."""
    m = _NEEDS.search(tx)
    if not m:
        return [], ""
    t = m.group(0)[6:].rstrip(" \t")
    t = re.sub(r",| and ", " ", t)
    toks = re.split(r"[ \t]+", t)
    if not t.strip(" \t") or any(a and not _NEEDS_TOKEN.match(a) for a in toks):
        return [], re.sub(r" +", " ", t.lstrip(" \t"))
    ks = sorted(seen)
    out: list[str] = []
    for a in toks:
        if not a:
            continue
        r = re.search("\u2013|-", a)
        if r:
            lo, hi = a[: r.start()], a[r.end() :]
            out += [k for k in ks if lo <= k <= hi]
        else:
            out.append(a)
    return out, ""


def _precond(tx: str, free: str) -> str:
    if "precondition met 20" in tx:
        return ""
    m = _APPROVED.search(tx)
    c = m.group(0) if m else ""
    if _PRECOND.search(c):
        return c[:40]
    if _PRECOND.search(free):
        return free[:40]
    return ""


def _ok(p: str, root: Path) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9_.@+/-]+", p) or p.startswith("/"):
        return False
    if "/" not in p and not re.search(r"\.[a-z]{1,5}$", p):
        return False
    if (root / p).exists():
        return True
    if "/" in p:
        return (root / p.rsplit("/", 1)[0]).is_dir()
    return False


def _files(b: str, root: Path) -> list[str]:
    """Files: line, else every backticked repo path in the block that exists."""
    m = re.search(r"Files:[^\n]*", b)
    o: list[str] = []
    if m:
        f = re.sub(r"(Reuse|shortcut|Test):.*", "", m.group(0)[6:], count=1)
        for p in re.findall(r"`([^`]+)`", f):
            o.append(re.sub(r"/$", "", p))
        return o
    for p in re.findall(r"`([^`]+)`", b):
        p = re.sub(r":[0-9]+(-[0-9]+)?$", "", p, count=1)
        p = re.sub(r"^\./", "", p)
        p = re.sub(r"/$", "", p)
        if _ok(p, root) and p not in o:
            o.append(p)
    return o


def parse(text: str, today: str, *, root: Path | None = None) -> list[Item]:
    """Items and steps of a todo.md. root: repo root for Files: inference (default cwd).
    today: unused by the awk parsers; kept for the caller's signature."""
    # shortcut: needs ranges cover letters seen so far (as awk does), not later ones;
    # upgrade if a range must span later steps.
    root = root or Path()
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    items: list[Item] = []
    cur: Item | None = None
    seen: set[str] = set()
    open_step: Step | None = None
    block: list[str] = []

    def close() -> None:
        nonlocal open_step, block
        if open_step is not None:
            b = "\n".join(block)
            open_step.files = _files(b, root)
        open_step, block = None, []

    for line in lines:
        m = _ITEM_NUM.match(line) or _ITEM_HDR.match(line)
        if m:
            close()
            t = re.match(r"^[0-9]+[a-z]*\. \[.\] \*\*(.*?)\*\*", line)
            title = t.group(1) if t else line.lstrip("#").strip()
            cur = Item(int(m.group(1)[1:]), title)
            items.append(cur)
            seen = set()
            continue
        sm = _STEP_A.match(line)
        if sm:
            let, st, tx = sm.groups()
        else:
            sm = _STEP_B.match(line)
            if sm:
                st, let, rest = sm.groups()
                tx = "**" + rest
        if sm:
            close()
            if cur is None:
                continue
            seen.add(let)
            nd, free = _needs(tx, seen)
            nm = re.match(r"\*\*(.*?)\*\*", tx)
            open_step = Step(
                f"#{cur.id} {let}",
                nm.group(1) if nm else tx,
                st,
                nd,
                [],
                tx,
                _precond(tx, free),
            )
            cur.steps.append(open_step)
            block = [line]
            continue
        if open_step is not None:
            if re.match(r"[^ \t]", line):
                close()
            else:
                block.append(line)
                open_step.text += "\n" + line
    close()
    return items
