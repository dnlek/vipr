"""Layer rules for the orchestrator package.

1. Nothing under orchestrator/ imports the `vipr` package.
2. The engine-side modules never call input() or print(); I/O lives at the edges.

The checker works on the AST, so strings and comments never false-positive.
"""

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATOR_DIR = REPO_ROOT / "orchestrator"

NO_IO_MODULES = {
    "engine.py",
    "state.py",
    "sources.py",
    "pipeline.py",
    "implement.py",
    "fixes.py",
    "pr_resume.py",
    "job.py",
    "choices.py",
    "store.py",
    "prices.py",
    "stats.py",
    "knowledge.py",
    "router.py",
    "learn.py",
    "notify.py",
}
IO_BUILTINS = {"input", "print"}


def _is_vipr_module(name: str | None) -> bool:
    return name is not None and (name == "vipr" or name.startswith("vipr."))


def check_source(source: str, filename: str) -> list[str]:
    """Return layer violations in `source` (a file under orchestrator/, named `filename`)."""
    violations: list[str] = []
    tree = ast.parse(source, filename=filename)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_vipr_module(alias.name):
                    violations.append(f"{filename}:{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and _is_vipr_module(node.module):
                violations.append(f"{filename}:{node.lineno}: from {node.module} import ...")
        elif isinstance(node, ast.Call) and Path(filename).name in NO_IO_MODULES:
            func = node.func
            if isinstance(func, ast.Name) and func.id in IO_BUILTINS:
                violations.append(f"{filename}:{node.lineno}: {func.id}(...)")
    return violations


def test_flags_top_level_import_of_vipr():
    assert check_source("import vipr\n", "orchestrator/engine.py") == [
        "orchestrator/engine.py:1: import vipr"
    ]


def test_flags_function_local_from_vipr_submodule_import():
    src = "def main():\n    from vipr.cli import parse_orchestrator_args\n"
    assert check_source(src, "orchestrator/__main__.py") == [
        "orchestrator/__main__.py:2: from vipr.cli import ..."
    ]


def test_ignores_vipr_names_inside_strings_and_comments():
    src = '# from vipr import x\ns = "import vipr"\n'
    assert check_source(src, "orchestrator/engine.py") == []


def test_ignores_orchestrator_imports_and_similar_prefixes():
    src = "from orchestrator.engine import Engine\nimport vipr_state\n"
    assert check_source(src, "orchestrator/pipeline.py") == []


def test_flags_print_in_engine_side_module():
    assert check_source('print("hi")\n', "orchestrator/pipeline.py") == [
        "orchestrator/pipeline.py:1: print(...)"
    ]


def test_flags_input_in_engine_side_module():
    src = "def ask():\n    return input('> ')\n"
    assert check_source(src, "orchestrator/pr_resume.py") == [
        "orchestrator/pr_resume.py:2: input(...)"
    ]


def test_allows_print_outside_engine_side_modules():
    assert check_source('print("hi")\ninput("x")\n', "orchestrator/__main__.py") == []


def test_ignores_print_call_text_in_strings_and_comments():
    src = '# print(x)\nmsg = "print(x) and input(y)"\n'
    assert check_source(src, "orchestrator/state.py") == []


def test_real_repo_has_no_layer_violations():
    violations: list[str] = []
    for path in sorted(ORCHESTRATOR_DIR.rglob("*.py")):
        rel = path.relative_to(REPO_ROOT).as_posix()
        violations += check_source(path.read_text(encoding="utf-8"), rel)
    assert violations == []
