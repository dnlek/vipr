import ast
import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

_SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git", ".tox", "dist", "build"}
_MAP_CHAR_LIMIT = 3000


def build_repo_map(work_dir: Path) -> str:
    py_files = sorted(_list_python_files(work_dir))
    if not py_files:
        return ""

    parts: list[str] = []
    total_chars = 0
    omitted = 0

    for rel_path in py_files:
        symbols = _parse_file_symbols(work_dir / rel_path)
        if not symbols:
            continue
        block = rel_path + "\n" + "".join(f"  {s}\n" for s in symbols)
        if total_chars > 0 and total_chars + len(block) > _MAP_CHAR_LIMIT:
            omitted += 1
            continue
        parts.append(block)
        total_chars += len(block)

    if not parts:
        return ""
    result = "\n".join(parts)
    if omitted:
        result += f"\n... ({omitted} more file(s) omitted)"
    return f"## Repo Map\n{result}"


def _list_python_files(work_dir: Path) -> list[str]:
    try:
        r = subprocess.run(
            ["git", "ls-files", "--", "*.py"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip():
            return [p for p in r.stdout.splitlines() if _not_noise(p)]
    except Exception:
        pass
    return [
        str(p.relative_to(work_dir))
        for p in work_dir.rglob("*.py")
        if _not_noise(str(p.relative_to(work_dir)))
    ]


def _not_noise(rel_path: str) -> bool:
    return not any(part in _SKIP_DIRS for part in Path(rel_path).parts)


def _parse_file_symbols(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=str(path))
    except (SyntaxError, OSError):
        return ["# parse error"]

    symbols: list[str] = []
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = _first_docstring(node)
            entry = f"def {_format_sig(node)}"
            symbols.append(entry + f': """{doc}"""' if doc else entry)
        elif isinstance(node, ast.ClassDef):
            doc = _first_docstring(node)
            symbols.append(f"class {node.name}:" + (f' """{doc}"""' if doc else ""))
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    cdoc = _first_docstring(child)
                    entry = f"  def {_format_sig(child)}"
                    symbols.append(entry + f': """{cdoc}"""' if cdoc else entry)
    return symbols


def _format_sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    try:
        args = ast.unparse(node.args)
    except Exception:
        args = "..."
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{node.name}({args}){ret}"


def _first_docstring(node: ast.AST) -> str:
    try:
        first = node.body[0]  # type: ignore[attr-defined]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            return first.value.value.splitlines()[0].strip()
    except (AttributeError, IndexError):
        pass
    return ""
