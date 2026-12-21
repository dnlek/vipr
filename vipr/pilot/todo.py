"""todo.md parser: port of the former awk parser plus the Files:
inference of the bash picker."""

import contextlib
import fcntl
import os
import re
from collections.abc import Iterator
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
    status: str = ""  # item line's checkbox ("x", " ") or "" for a ## header


_STEP_A = re.compile(r"^[ \t]*([a-z][0-9]*)\. \[(.)\] (.*)$")
_STEP_B = re.compile(r"^[ \t]*- \[(.)\] \*\*([a-z][0-9]*)\. (.*)$")
_ITEM_NUM = re.compile(r"^[0-9]+[a-z]*\. \[.\] \*\*(#[0-9]+)")
_ITEM_HDR = re.compile(r"^##+ [^#]*(#[0-9]+)")
_NEEDS = re.compile(r"needs [^;)]*")
_NEEDS_TOKEN = re.compile("^[a-z][0-9]*((\u2013|-)[a-z][0-9]*)?$")
_ITEM_REF = re.compile(r"^#[0-9]+$")
_PRECOND = re.compile(
    r"top[- ]?ups?|tops up|precondition|first, stop if|stop if (lower|less|below|not)"
    r"|only (after|once|when)|requires? "
)
_APPROVED = re.compile(r"approved [^:;)]*: [^;)]*")


def _meta(tx: str) -> str:
    """Leading parenthesis groups right after "**name**" (balanced), joined with "; "."""
    m = re.match(r"\*\*.*?\*\*", tx)
    r = tx[m.end() :] if m else tx
    out: list[str] = []
    while True:
        r = r.lstrip(" \t")
        if not r.startswith("("):
            break
        d = 0
        for i, c in enumerate(r):
            d += (c == "(") - (c == ")")
            if d == 0:
                out.append(r[1:i])
                r = r[i + 1 :]
                break
        else:
            out.append(r[1:])
            break
    return "; ".join(out)


_KIND = re.compile(r"(?<![\w\"'-])kind: ?([\w.-]+?)\.?(?:\s|$|[;,)])")
_SIZE = re.compile(r"(XS|S|M|L|XL)")
_MODEL = re.compile(r"(haiku|sonnet|opus|agy(:\S+)?)")
_KIND_TAGS = ("docs", "tests", "security")


def step_kind(step: Step) -> str:
    """Explicit "kind: <word>", else "<size>-<model>[-tags]" from the meta, else "unknown"."""
    m = _KIND.search(step.text)
    if m:
        return m.group(1)
    parts = [p.strip() for p in _meta(step.text).split(";")]
    size = next((p for p in parts if _SIZE.fullmatch(p)), "")
    model = next((p for p in parts if _MODEL.fullmatch(p)), "")
    if not size or not model:
        return "unknown"
    tags = [t for t in _KIND_TAGS if t in parts]
    return "-".join([size, model.split(":")[0], *tags])


def _needs(tx: str, seen: set[str]) -> tuple[list[str], str]:
    """(needs, free text) from "needs <list>" in the step's meta parenthesis only.
    Entries: bare letters, "#N" (whole item), "#N x" (step of item N)."""
    m = _NEEDS.search(_meta(tx))
    if not m:
        return [], ""
    t = re.sub(r"\(.*", "", m.group(0)[6:]).rstrip(" \t")
    toks: list[str] = []
    for part in re.split(r",| and ", t):
        ws = part.split()
        i = 0
        while i < len(ws):
            w = ws[i]
            if _ITEM_REF.match(w) and i + 1 < len(ws) and _NEEDS_TOKEN.match(ws[i + 1]):
                toks.append(f"{w} {ws[i + 1]}")
                i += 1
            else:
                toks.append(w)
            i += 1
    ok = [_ITEM_REF.match(a.split(" ")[0]) or _NEEDS_TOKEN.match(a) for a in toks]
    if not toks or not all(ok):
        return [], re.sub(r" +", " ", t.lstrip(" \t"))
    ks = sorted(seen)
    out: list[str] = []
    for a in toks:
        r = re.search("\u2013|-", a) if not a.startswith("#") else None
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
            im = re.match(r"^[0-9]+[a-z]*\. \[(.)\]", line)
            cur = Item(int(m.group(1)[1:]), title, status=im.group(1) if im else "")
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


@contextlib.contextmanager
def _locked(root: Path) -> Iterator[Path]:
    tl = root / "todo.md"
    with (root / "todo.md.lock").open("a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield tl


def _write(tl: Path, text: str) -> None:
    tmp = tl.with_name(f"{tl.name}.{os.getpid()}.tmp")
    tmp.write_text(text)
    tmp.replace(tl)  # atomic: os.replace


def mark(root: Path, id: str, letter: str, status: str) -> None:
    """Set step `letter` of item `id` ("#5" or "5") to status; flock + re-read + atomic replace.
    Raises KeyError when the step is absent."""
    num = id.lstrip("#")
    with _locked(root) as tl:
        lines = (tl.read_text() if tl.is_file() else "").split("\n")
        cur = ""
        for i, line in enumerate(lines):
            m = _ITEM_NUM.match(line) or _ITEM_HDR.match(line)
            if m:
                cur = m.group(1)[1:]
                continue
            if cur != num:
                continue
            a, b = _STEP_A.match(line), _STEP_B.match(line)
            if not ((a and a.group(1) == letter) or (b and b.group(2) == letter)):
                continue
            lines[i] = re.sub(r"\[.\]", f"[{status}]", line, count=1)
            _write(tl, "\n".join(lines))
            return
    raise KeyError(f"#{num} {letter}")


def append_item(root: Path, text: str) -> None:
    """Append text to todo.md under the lock (newline-terminated)."""
    with _locked(root) as tl:
        cur = tl.read_text() if tl.is_file() else ""
        if cur and not cur.endswith("\n"):
            cur += "\n"
        _write(tl, cur + text.rstrip("\n") + "\n")
