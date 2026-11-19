"""
Live terminal status for LLM call phases.

Main-thread calls get a live-updating single-line spinner on stderr.
Worker-thread calls (parallel reviews) get simple log messages that the
StatusAwareHandler routes cleanly around any active main-thread spinner.
"""
import logging
import sys
import threading
import time

log = logging.getLogger(__name__)

_IS_TTY = sys.stderr.isatty()
_active: "LiveStatus | None" = None
_term_lock = threading.RLock()  # serialises all terminal writes; RLock so signal handler can reenter


# ── Formatters ────────────────────────────────────────────────────────────────

def _fmt_elapsed(sec: float) -> str:
    s = int(sec)
    return f"{s // 60}m {s % 60:02d}s" if s >= 60 else f"{s}s"


def _trunc(s: str, n: int = 28) -> str:
    return ("…" + s[-(n - 1):]) if len(s) > n else s


def phase_label(tag: str) -> str:
    """Map an LLM call tag to a human-readable phase name."""
    _MAP = {
        "implement": "Implementing",
        "plan":      "Planning",
        "fix":       "Fixing",
        "tool-fix":  "Fixing errors",
        "llm":       "Thinking",
        "agent":     "Thinking",
    }
    if tag in _MAP:
        return _MAP[tag]
    if tag.startswith("review:"):
        return f"Reviewing ({tag[7:]})"
    if tag.startswith("edit-retry:"):
        return f"Retrying edit ({_trunc(tag[11:])})"
    if tag.startswith("edit-split:"):
        return f"Splitting edit ({_trunc(tag[11:])})"
    return tag.replace("-", " ").replace(":", ": ").title()


def format_tool_label(tool_name: str, args: dict) -> str:
    """Return a short human-readable description of a tool invocation."""
    a = args
    if tool_name == "get_code":
        return f"Reading  {a.get('path', '?')}"
    if tool_name == "get_function":
        return f"Reading function  {a.get('name', '?')}  ({a.get('path', '?')})"
    if tool_name == "get_lines":
        return f"Reading  {a.get('path', '?')}:{a.get('start', '?')}-{a.get('end', '?')}"
    if tool_name == "search_file":
        return f"Searching  {a.get('path', '?')}  — {a.get('query', '')!r}"
    if tool_name == "search_repo":
        return f"Searching  {a.get('query', '')!r}"
    if tool_name == "run_command":
        cmd = str(a.get("cmd", a.get("command", "?")))
        return f"Running  {cmd if len(cmd) <= 60 else cmd[:57] + '...'}"
    if tool_name == "run_tests":
        return "Running tests"
    if tool_name == "run_linter":
        return "Running linter"
    return f"{tool_name}({', '.join(f'{k}={v!r}' for k, v in a.items())})"


# ── Public event API ──────────────────────────────────────────────────────────

def tool_event(label: str) -> None:
    """Print a tool-call line cleanly interleaved with any active spinner."""
    with _term_lock:
        status = _active
        if status and status._use_tty:
            status._erase_nolock()
        sys.stderr.write(f"  ↳ {label}\n")
        sys.stderr.flush()
        if status and status._use_tty and not status._done:
            status._draw_nolock()


def phase_detail(label: str) -> None:
    """Print a non-tool progress line (e.g. context summary) like tool_event but with a · prefix."""
    line = label.replace("\n", " ").strip()
    if len(line) > 200:
        line = line[:197] + "…"
    with _term_lock:
        status = _active
        if status and status._use_tty:
            status._erase_nolock()
        sys.stderr.write(f"  · {line}\n")
        sys.stderr.flush()
        if status and status._use_tty and not status._done:
            status._draw_nolock()


# ── LiveStatus ────────────────────────────────────────────────────────────────

class LiveStatus:
    """
    Context manager that shows live status during an LLM call.

    On the main thread with a TTY: live-updating spinner (rewrites the same line).
    On worker threads or non-TTY: simple log messages (start + done).
    """

    def __init__(self, phase: str) -> None:
        self.phase = phase
        self._start = time.time()
        self._prompt = 0
        self._compl = 0
        self._width = 0
        self._done = False
        self._use_tty = _IS_TTY and threading.current_thread() is threading.main_thread()

    def __enter__(self) -> "LiveStatus":
        global _active
        if self._use_tty:
            _active = self
            with _term_lock:
                self._draw_nolock()
        else:
            log.info("  %s...", self.phase)
        return self

    def __exit__(self, *_: object) -> None:
        global _active
        if _active is self:
            _active = None
        if self._use_tty:
            with _term_lock:
                self._erase_nolock()

    def tick(self, prompt: int = 0, compl: int = 0) -> None:
        """Update token counts and redraw (called from the poll loop every 0.5 s)."""
        if prompt:
            self._prompt = prompt
        if compl:
            self._compl = compl
        if self._use_tty and not self._done:
            with _term_lock:
                self._draw_nolock()

    def finish(self, prompt: int = 0, compl: int = 0) -> None:
        """Erase the spinner and print a compact completion summary."""
        global _active
        self._done = True
        if _active is self:
            _active = None
        if prompt:
            self._prompt = prompt
        if compl:
            self._compl = compl
        elapsed = _fmt_elapsed(time.time() - self._start)
        tok = (
            f", ↑{self._prompt:,} ↓{self._compl:,} tok"
            if (self._prompt or self._compl) else ""
        )
        if self._use_tty:
            with _term_lock:
                self._erase_nolock()
                sys.stderr.write(f"  {self.phase} done ({elapsed}{tok})\n")
                sys.stderr.flush()
        else:
            log.info("  %s done (%s%s)", self.phase, elapsed, tok)

    # ── Internal (call only while holding _term_lock) ─────────────────────────

    def _draw_nolock(self) -> None:
        if self._done:
            return
        elapsed = _fmt_elapsed(time.time() - self._start)
        tok = (
            f", ↑{self._prompt:,} ↓{self._compl:,}"
            if (self._prompt or self._compl) else ""
        )
        line = f"  {self.phase}... ({elapsed}{tok})"
        pad = max(0, self._width - len(line))
        sys.stderr.write(f"\r{line}{' ' * pad}")
        sys.stderr.flush()
        self._width = len(line)

    def _erase_nolock(self) -> None:
        if self._width > 0:
            sys.stderr.write(f"\r{' ' * self._width}\r")
            sys.stderr.flush()
            self._width = 0


# ── Logging handler ───────────────────────────────────────────────────────────

class StatusAwareHandler(logging.StreamHandler):
    """
    Logging handler that erases the active spinner before writing a log record
    and redraws it after, so log output and the status line never collide.
    """

    def __init__(self) -> None:
        super().__init__(sys.stderr)

    def emit(self, record: logging.LogRecord) -> None:
        with _term_lock:
            status = _active
            if status and status._use_tty:
                status._erase_nolock()
            logging.StreamHandler.emit(self, record)
            if status and status._use_tty and not status._done:
                status._draw_nolock()
