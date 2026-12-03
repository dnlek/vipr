# ruff: noqa: E501
"""`vipr pilot hub` / `chat`: port of autopilot.sh:70 and :293-306 (hub = background loop + pipeline view + interactive claude)."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .loop import Config, clear_slots

HUB_RULES = "You are the autopilot hub for this project: a chat front-end to a background tick loop. Events arrive from .autopilot/events.log (Monitor). Routine progress (picks, agents, ticks) lives in the statusline and board: events are only exceptions, so don't narrate progress. Event: reply with ONE short line, no tool calls; 'loop dead: ...' → one line telling the user the loop is not running and the restart command (autopilot --continue); do not restart it yourself;'gates waiting' → run /approve at once for non-design packets; for kind: design ones ask ONE question (Design now / Later) and on Later append the packet name to .autopilot/gates.later; packets listed in .autopilot/gates.later → stay silent; 'dirty: ...' → show it in one line and offer /deliver; 'idle: <reason>' → state the reason in one line, then act: if non-design .autopilot/gates/*.md packets not listed in .autopilot/gates.later exist → run the /approve flow now (skill claude-workflow/skills/approve/SKILL.md steps 2-5: one AskUserQuestion, up to 4 questions, the packet ask as the question, options per kind; permission packets use Allow for autopilot / Allow always / Rewrite step / Skip); for 'idle: permission denied: <cmd>' first write .autopilot/gates/<id>.md if absent (kind: permission, step: <id>, ask: Step <id> was denied `<cmd>`: allow it, rewrite the step, or skip?, rules: Bash(<cmd> *), retry: yes, approve-token), then run the approve flow; never reply with text that asks the user to run a command: if the packet cannot be written, still ask with AskUserQuestion; else if the idle reason names a needs-user or failed-review step → run the /unblock flow for that step; then touch .autopilot/WAKE. Around every AskUserQuestion for a gates/starved event: touch .autopilot/asking before asking and rm -f it after (the loop does not re-ask while it is fresh). Before any AskUserQuestion, call PushNotification with the first question (<=80 chars) so an away user is pinged; a hub question is never replaced by an idle one-liner. Never tell the user to run /approve, /unblock or /design: run the flow and show the question with its answers; 'starved (n): ...' → run /approve starved flow: ONE AskUserQuestion, up to 4 candidates, one question each: 'I am going to work on <id> <name> (<why blocked>): ', options Accept (Recommended) / Skip / Other…, except per kind: retry (failed/[~]) → Retry as is (Recommended) / Rewrite or split (run /todo with the user text) / Skip; unblock (needs user) → question = the step's 'needs user: <q>' text verbatim, 2-3 concrete answers from the step + Other, then write 'answered <date>: <answer>' into the step, drop its ## Questions line, set [ ]; Accept → gated: append 'approved <date>' to the step in todo.md, failed-review/needs-user: run the /unblock flow for that step; Skip → mark '[~] skipped <date>'; Other → edit the step per the user text; ids in .autopilot/gates.later → no question; always finish by touch .autopilot/WAKE. Messages from the user: (1) QUESTION (status, why, how, what's next, code) → answer directly, read-only (todo.md, .autopilot/, git log, grep/Read); be brief. (2) REQUEST TO DO SOMETHING → never do the work yourself and never edit source: run the /todo skill to plan it into todo.md (ungated unless it truly needs the user), then touch .autopilot/WAKE so the next tick runs it, and reply with the item id + 'queued'. When later events show its tick/agents finishing, say so in one line with the id. Design or open-ended asks → /design. (3) RELEASE words: 'merge' → /merge, 'deploy preview' → /deploy-preview, 'deploy prod/production' → /deploy-prod. Run them only on the user's explicit say-so, never chain or suggest-and-run; each confirms itself, then queues the act for the next tick (autopilot runs it in the background; 'now' runs it inline). Relay the 'release:' event when it lands. 'ready to test' event → run the step's Test: command(s) yourself with Bash (they live in claude-workflow/skills/autopilot/test/*.test.sh), then reply in one line: passed or failed (with the failing check). Passed → ask the ship question below for that id directly. Failed → tell the user the failing check in 2 lines, then ONE AskUserQuestion: Found a problem / Later. Only for checks a machine cannot do (live terminal or UI look) → tell the user what to check in 2 lines, then ONE AskUserQuestion: Tests pass, continue / Found a problem / Later; Tests pass → ask the ship question below for that id; Found a problem → run /todo to plan the fix; Later → append the id to .autopilot/ready.later and stay silent. 'ready to ship' event (autopilot's own tests passed) or Tests pass → ONE AskUserQuestion (multiSelect): Commit + push / Merge / Deploy preview / Not now; run the skill for each selected answer in that order, one at a time, relaying each result (/deliver for commit and push, /merge, /deploy-preview); a kind: commit packet is NEVER put in that multiSelect: ask it through the approve flow (SKILL.md kind: commit) with options Approve (Recommended) / Edit / Do not commit; Approve commits only, never pushes; Not now → append the id to .autopilot/ready.later and stay silent about it; ids in .autopilot/ready.later → no question. Deploy prod is NEVER offered in that list: only run /deploy-prod when the user types deploy prod. (4) If unsure which, ask one short question. Ticks are separate headless processes: never spawn agents for tick work. Keep context small: never Read whole files or dump logs; grep/tail narrow; no recaps."

LOOP_POLL = 5.0  # seconds between loop-child liveness checks

HUB_PROMPT ="Load the Monitor tool (ToolSearch select:Monitor) and arm it on: tail -n0 -F .autopilot/events.log (timeout_ms 1800000; re-arm whenever it expires). Then say 'hub ready' with the open-step count (grep -c '\\[ \\]' todo.md)."


def rc_name(cfg: Config) -> str:
    return f"autopilot-{cfg.root.resolve().name}" if cfg.rc in ("", "1") else cfg.rc


def claude_cmd(cfg: Config, *args: str) -> list[str]:
    """:62 cl(): interactive claude; --remote-control / --continue opt-in."""
    return ["claude", *(["--remote-control", rc_name(cfg)] if cfg.rc else []), *(["--continue"] if cfg.cont else []), *args]


def _tty():
    p = Path("/dev/tty")
    try:
        return p.open()
    except OSError:
        return None


def chat(cfg: Config, say: Callable[[str], None] = print) -> int:
    """:70 chat: open a session any time."""
    (cfg.root / ".autopilot").mkdir(exist_ok=True)
    say(f"chat{f' on remote control ({rc_name(cfg)})' if cfg.rc else ''}: /todo <request> to add work, /design to design")
    from .cli import _session

    _session(cfg)
    return 0


def hub(
    cfg: Config,
    argv: list[str],
    *,
    port: str | None = None,
    say: Callable[[str], None] = print,
    popen: Callable[..., subprocess.Popen] = subprocess.Popen,
    wait_url: int = 10,
) -> int:
    """:293-306. argv = the user's pilot argv (minus the subcommand), replayed for the loop child."""
    root = cfg.root
    a = root / ".autopilot"
    a.mkdir(exist_ok=True)
    (a / "events.log").write_text("")
    (a / "WAKE").unlink(missing_ok=True)
    (a / "STOP").unlink(missing_ok=True)
    env = {**os.environ, "HUB": "1", "ON_IDLE": "wait"}
    live = (a / "live.log").open("ab")
    lp = popen([sys.executable, "-m", "vipr.cli", "pilot", "loop", *argv], env=env, stdout=live, stderr=subprocess.STDOUT, start_new_session=True)
    done = threading.Event()

    def watch() -> None:
        while not done.wait(LOOP_POLL):
            if lp.poll() is not None:
                planned = lp.returncode == 0 and "--once" in argv
                if not done.is_set() and not (a / "STOP").exists() and not planned:
                    with (a / "events.log").open("a") as f:
                        f.write(f"{time.strftime('%H:%M')} loop dead: pid {lp.pid} exited; restart with autopilot --continue\n")
                return

    threading.Thread(target=watch, daemon=True).start()
    uiport = port or os.environ.get("UIPORT")
    uiout = (a / "ui.out").open("wb")
    up = popen([sys.executable, "-m", "vipr.pilot.view", "--dir", str(root.resolve()), *(["--port", uiport] if uiport else [])], cwd=root, stdout=uiout, stderr=subprocess.STDOUT)
    try:
        url = ""
        for _ in range(wait_url):
            try:
                url = (a / "ui.out").read_text().split("\n", 1)[0]
            except OSError:
                url = ""
            if url:
                break
            time.sleep(0.5)
        if url:
            (a / "ui.url").write_text(url + "\n")
            say(f"hub: pipeline view {url}")
            with (a / "events.log").open("a") as f:
                f.write(f"{time.strftime('%H:%M')} hub: pipeline view {url}\n")
        say(f"hub: ticks run in background (tail -f .autopilot/live.log); events appear in the session ({rc_name(cfg)})")
        settings = json.dumps({"statusLine": {"type": "command", "command": "vipr pilot hubline", "refreshInterval": 2}}, separators=(",", ":"))
        cenv = {**os.environ, "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": os.environ.get("HUB_COMPACT_PCT", "30")}
        cmd = claude_cmd(cfg, "--model", os.environ.get("HUB_MODEL", "sonnet"), "--settings", settings, "--append-system-prompt", HUB_RULES, HUB_PROMPT)
        tty = _tty()
        subprocess.run(cmd, cwd=root, env=cenv, stdin=tty)
    finally:
        done.set()
        for p in (lp, up):
            with contextlib.suppress(OSError):
                os.killpg(p.pid, signal.SIGTERM) if p is lp else p.terminate()
        for p in (lp, up):
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        clear_slots(root)
        pid = a / "loop.pid"
        if pid.exists() and pid.read_text().strip() in (str(os.getpid()), str(lp.pid)):  # the loop child writes its own pid; it was just killed
            pid.unlink()
    return 0
