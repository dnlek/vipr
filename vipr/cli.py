from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _tool_cli_kv_pairs(pairs: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in pairs:
        if "=" not in item:
            raise SystemExit(f"Invalid --arg (expected KEY=VALUE): {item!r}")
        k, _, v = item.partition("=")
        k, v = k.strip(), v.strip()
        if not k:
            raise SystemExit(f"Invalid --arg: {item!r}")
        out[k] = v
    return out



def _apply_orchestrator_config_for_tool_cli(work_dir: Path, allow_run_command: bool) -> None:
    """Minimal orchestrator.config setup so run_tests / run_linter / run_command behave."""
    from orchestrator import config as oc
    from orchestrator.config import load_config_file

    oc.WORK_DIR = work_dir.resolve()
    cfg = load_config_file([oc.WORK_DIR])
    cmds = cfg.get("commands", {})
    tool_cfg = cfg.get("tools", {})
    oc.GIT_CMD = cmds.get("git", tool_cfg.get("git_cmd", "git"))
    oc.GH_CMD = cmds.get("gh", tool_cfg.get("gh_cmd", "gh"))
    oc.CYCLE_TOOLS = list(cfg.get("cycle", {}).get("tools", []))
    agent_cfg = cfg.get("agent", {})
    oc.AGENT_ALLOW_RUN_COMMAND = allow_run_command or agent_cfg.get("allow_run_command", False)


def main_tool(argv: list[str]) -> None:
    """Run a single agent tool and print its return string (for debugging)."""
    from orchestrator.tools import execute_tool
    from orchestrator.tools.registry import TOOL_REGISTRY

    parser = argparse.ArgumentParser(
        prog="vipr tool",
        description=(
            "Run one orchestrator agent tool and print its string result. "
            "Reads .vipr.toml in --work-dir for cycle tools and allow_run_command. "
            "Cycle tools come from [cycle].tools only."
        ),
    )
    parser.add_argument(
        "tool_name",
        choices=sorted(TOOL_REGISTRY.keys()),
        help="Registered tool name",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Project root (default: current working directory)",
    )
    parser.add_argument(
        "--branch",
        default="",
        help="Branch placeholder for run_tests / run_linter",
    )
    parser.add_argument("--task-id", default="", help="Task id placeholder for cycle tools")
    parser.add_argument(
        "-a",
        "--arg",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Tool argument (repeatable); merged after --args-json",
    )
    parser.add_argument(
        "--args-json",
        default=None,
        help='JSON object for tool args (merged first), e.g. \'{"path":"src/x.py"}\'',
    )
    parser.add_argument(
        "--allow-run-command",
        action="store_true",
        help="Enable run_command shell (overrides .vipr.toml for this invocation)",
    )
    ns = parser.parse_args(argv)
    work_dir = (ns.work_dir or Path.cwd()).resolve()
    _apply_orchestrator_config_for_tool_cli(work_dir, ns.allow_run_command)

    tool_args: dict = {}
    if ns.args_json:
        tool_args.update(json.loads(ns.args_json))
    tool_args.update(_tool_cli_kv_pairs(ns.arg))

    out = execute_tool(ns.tool_name, tool_args, work_dir, ns.branch, ns.task_id)
    print(out.rstrip("\n"))


def main_complete(args: list[str] | None = None) -> None:
    """Read one JSON job on stdin, print one JSON result line (bad job: ok=false, exit 0)."""
    from orchestrator.harness.job import JobError, parse_job, run_job

    args = args or []
    db = None
    if "--db" in args:  # shortcut: bare `--db PATH` scan, no argparse; upgrade with more flags
        i = args.index("--db")
        db = args[i + 1] if i + 1 < len(args) else None
    try:
        result = run_job(parse_job(json.loads(sys.stdin.read())), db=db)
        out = result.to_dict()
    except (JobError, ValueError) as e:  # JSONDecodeError is a ValueError
        out = {"ok": False, "error": {"code": "bad_job", "message": str(e)}}
    print(json.dumps(out))


def main_stats(args: list[str]) -> None:
    import argparse

    from orchestrator.harness.stats import stats

    p = argparse.ArgumentParser(prog="vipr stats")
    p.add_argument("--days", type=float, default=30)
    p.add_argument("--by", choices=["model", "arm"], default="model")
    p.add_argument("--db")
    p.add_argument("--json", action="store_true")
    ns = p.parse_args(args)
    rows = stats(ns.db, ns.days, ns.by)
    if ns.json:
        print(json.dumps(rows))
        return

    def fmt(v: object) -> str:
        if v is None:
            return "-"
        return f"{v:.4g}" if isinstance(v, float) else str(v)

    head = list(rows[0]) if rows else ["kind", ns.by]
    table = [head] + [[fmt(v) for v in r.values()] for r in rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
    for row in table:
        print("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip())


def main_knowledge(args: list[str]) -> None:
    import argparse

    from orchestrator.harness import knowledge

    p = argparse.ArgumentParser(prog="vipr knowledge")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--kind", required=True)
    a.add_argument("--type", required=True, choices=knowledge.TYPES)
    a.add_argument("--scope")
    a.add_argument("--status", choices=knowledge.STATUSES)
    a.add_argument("--db")
    a.add_argument("files", nargs="+")
    sh = sub.add_parser("show")
    sh.add_argument("--kind", required=True)
    sh.add_argument("--scope")
    sh.add_argument("--limit", type=int, default=10)
    sh.add_argument("--query", default="")
    sh.add_argument("--db")
    il = sub.add_parser("import-learned")
    il.add_argument("path")
    il.add_argument("--scope")
    il.add_argument("--db")
    rt = sub.add_parser("retire")
    rt.add_argument("id")
    rt.add_argument("--db")
    ls = sub.add_parser("ls")
    ls.add_argument("--kind")
    ls.add_argument("--db")
    ns = p.parse_args(args)
    if ns.cmd == "add":
        from orchestrator.index import default_embedder

        texts = [t for f in ns.files for t in knowledge.split_file(f)]
        ids = knowledge.add(ns.kind, ns.type, texts, ns.files[0], default_embedder(), ns.db,
                        status=ns.status, scope=ns.scope)
        print(f"added {len(ids)} {ns.type} item(s) to {ns.kind}")
        return
    if ns.cmd == "show":
        from orchestrator.index import default_embedder

        items, _ = knowledge.search(ns.kind, ns.query, k=ns.limit,
                                    embed=default_embedder() if ns.query else None,
                                    db=ns.db, scope=ns.scope)
        block = knowledge.format_block(items)
        if block:
            print(block)
        return
    if ns.cmd == "import-learned":
        import re
        from pathlib import Path

        from orchestrator.index import default_embedder

        embed = default_embedder()
        by_kind: dict[str, list[str]] = {}
        for line in Path(ns.path).read_text(encoding="utf-8").splitlines():
            # `- [executor] text` or `- executor: text` / `- scout:<name>: text`
            m = re.match(r"\s*[-*]\s*(?:\[([^\]]+)\]|((?:scout:[^:\s]+|\w+)):)\s*(.+)", line)
            if not m:
                continue
            text = re.sub(r"\s*\(n=\d+[^)]*\)\s*$", "", m.group(3)).strip()
            if text:
                by_kind.setdefault(m.group(1) or m.group(2), []).append(text)
        n = 0
        for kind, texts in by_kind.items():
            have = {r["text"] for r in knowledge.ls(kind, ns.db) if r["scope"] in (None, ns.scope)}
            new = [t for t in dict.fromkeys(texts) if t not in have]
            n += len(knowledge.add(kind, "rule", new, "learned.md", embed, ns.db,
                                   status="active", scope=ns.scope))
        print(f"imported {n} rule(s)")
        return
    if ns.cmd == "retire":
        if knowledge.get(ns.id, ns.db) is None:
            sys.exit(f"no such item: {ns.id}")
        knowledge.set_status(ns.id, "retired", "cli", ns.db)
        print(f"retired {ns.id}")
        return
    for r in knowledge.ls(ns.kind, ns.db):
        text = r["text"].replace("\n", " ")[:60]
        print(f"{r['id']}  {r['kind']}  {r['type']}  {r['status']}  uses={r['uses']}  {text}")


def main(argv: list[str] | None = None) -> None:
    """Console script entry: ``vipr pilot …`` or ``vipr tool …`` (debugging)."""
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if argv_list and argv_list[0] == "tool":
        main_tool(argv_list[1:])
        return

    if argv_list and argv_list[0] == "pilot":
        from vipr.pilot.cli import main as pilot_main

        sys.exit(pilot_main(argv_list[1:]))

    if argv_list and argv_list[0] == "complete":
        main_complete(argv_list[1:])
        return

    if argv_list and argv_list[0] == "stats":
        main_stats(argv_list[1:])
        return

    if argv_list and argv_list[0] == "knowledge":
        main_knowledge(argv_list[1:])
        return

    if argv_list and argv_list[0] == "learn":
        from vipr.learn_cli import main_learn

        sys.exit(main_learn(argv_list[1:]))

    if argv_list and argv_list[0] == "init":
        from vipr.init import main as init_main

        sys.exit(init_main(argv_list[1:]))

    if argv_list and argv_list[0] == "release":
        from vipr.release import main as release_main

        sys.exit(release_main(argv_list[1:]))

    sys.exit(
        "usage: vipr {init [--yes] [--force],complete,knowledge,learn,pilot,release,stats,tool} ..."
    )


if __name__ == "__main__":
    main()
