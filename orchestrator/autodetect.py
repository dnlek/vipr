"""
Project stack auto-detection.

Scans the work directory (and immediate subdirectories) on startup to identify
project type, package manager, and available commands for test / lint / syntax /
run / build.  Results are stored in ProjectProfile and used to:
  - Populate CYCLE_TOOLS when no explicit config is given
  - Inject a compact project summary into LLM prompts
"""
import json
import logging
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

_SKIP_DIRS = {
    "__pycache__", ".venv", "venv", "env", "node_modules", ".git",
    ".tox", "dist", "build", ".next", ".nuxt", "coverage", ".pytest_cache",
    "target", ".pio", ".arduino15", ".cache", "out", ".mypy_cache",
}

# Subdirectory names that strongly suggest a sub-project root
_SUBPROJECT_HINTS = {
    "backend", "frontend", "client", "server", "api", "app", "src",
    "web", "mobile", "lib", "core", "service", "worker", "bot",
    "firmware", "embedded", "hw",
}

# Timeout overrides for slow tools (seconds)
_TOOL_TIMEOUTS: dict[str, int] = {
    "pio run": 180,
    "pio test": 120,
    "idf.py build": 300,
    "arduino-cli compile": 120,
}


@dataclass
class StackProfile:
    """A single detected project stack (Python, Node.js, Arduino, etc.)."""
    name: str          # Human-readable: "Python (uv)", "Node.js (pnpm)"
    stack_type: str    # "python" | "nodejs" | "arduino" | "makefile"
    root: str          # Relative path from work_dir: "." | "backend" | "frontend"
    runner: str        # Primary runner: "uv" | "pip" | "npm" | "pnpm" | "pio"
    test_cmd: str | None = None
    lint_cmd: str | None = None
    syntax_cmd: str | None = None
    run_cmd: str | None = None
    build_cmd: str | None = None

    def _prefix(self) -> str:
        return f"cd {self.root} && " if self.root != "." else ""

    def _full(self, cmd: str | None) -> str | None:
        return (self._prefix() + cmd) if cmd else None

    def as_cycle_tools(self) -> list[dict]:
        """Return CYCLE_TOOLS-format dicts for test and lint commands."""
        label = self.root if self.root != "." else self.stack_type
        tools = []
        if self.test_cmd:
            entry: dict = {
                "name": f"test:{label}",
                "command": self._full(self.test_cmd),
                "type": "test",
            }
            timeout = next(
                (t for k, t in _TOOL_TIMEOUTS.items() if self.test_cmd.startswith(k)), None
            )
            if timeout:
                entry["timeout"] = timeout
            tools.append(entry)
        if self.lint_cmd:
            tools.append({
                "name": f"lint:{label}",
                "command": self._full(self.lint_cmd),
                "type": "lint",
            })
        return tools

    def one_line_summary(self) -> str:
        """Compact single-line summary for LLM context injection."""
        cmds = []
        if self.test_cmd:
            cmds.append(f"test={self._full(self.test_cmd)}")
        if self.lint_cmd:
            cmds.append(f"lint={self._full(self.lint_cmd)}")
        if self.run_cmd:
            cmds.append(f"run={self._full(self.run_cmd)}")
        if self.build_cmd:
            cmds.append(f"build={self._full(self.build_cmd)}")
        cmd_str = " | ".join(cmds)
        loc = f" [{self.root}/]" if self.root != "." else ""
        return f"{self.name}{loc}: {cmd_str}" if cmd_str else f"{self.name}{loc}"


@dataclass
class ProjectProfile:
    """All detected stacks for a project (single-stack or monorepo)."""
    work_dir: Path
    stacks: list[StackProfile] = field(default_factory=list)

    @property
    def is_monorepo(self) -> bool:
        roots = {s.root for s in self.stacks}
        return len(roots) > 1 or (roots and "." not in roots)

    def as_cycle_tools(self) -> list[dict]:
        tools: list[dict] = []
        for s in self.stacks:
            tools.extend(s.as_cycle_tools())
        return tools

    def as_context_str(self) -> str:
        """Compact multi-line summary for injection into LLM prompts."""
        if not self.stacks:
            return ""
        lines = ["## Project Stack"]
        for s in self.stacks:
            lines.append(f"- {s.one_line_summary()}")
        return "\n".join(lines)

    def log_summary(self) -> None:
        mono = " (monorepo)" if self.is_monorepo else ""
        log.info("Project profile%s: %d stack(s) detected", mono, len(self.stacks))
        for s in self.stacks:
            log.info(
                "  %-28s  test=%-40s  lint=%s",
                s.name + (f" [{s.root}]" if s.root != "." else ""),
                s.test_cmd or "—",
                s.lint_cmd or "—",
            )


# ── Public entry point ────────────────────────────────────────────────────────

def detect_project(work_dir: Path) -> ProjectProfile:
    """
    Scan work_dir and its immediate subdirectories.  Returns a ProjectProfile
    containing one StackProfile per detected project root.
    """
    profile = ProjectProfile(work_dir=work_dir)

    candidates: list[tuple[Path, str]] = [(work_dir, ".")]
    for child in sorted(work_dir.iterdir()):
        if not child.is_dir():
            continue
        if child.name in _SKIP_DIRS or child.name.startswith("."):
            continue
        # Include if it looks like a sub-project root or contains key indicator files
        if child.name in _SUBPROJECT_HINTS or _has_project_indicator(child):
            candidates.append((child, child.name))

    for path, rel in candidates:
        stacks = _detect_directory(path, rel)
        profile.stacks.extend(stacks)

    profile.stacks = _deduplicate(profile.stacks)
    profile.log_summary()
    return profile


# ── Per-directory detection ───────────────────────────────────────────────────

def _has_project_indicator(path: Path) -> bool:
    for name in ("package.json", "pyproject.toml", "setup.py", "requirements.txt",
                 "platformio.ini", "Makefile", "CMakeLists.txt"):
        if (path / name).exists():
            return True
    return bool(list(path.glob("*.ino")))


def _detect_directory(path: Path, rel: str) -> list[StackProfile]:
    stacks: list[StackProfile] = []

    # Arduino/ESP32 first — takes precedence over a possible Makefile in same dir
    arduino = _detect_arduino(path, rel)
    if arduino:
        stacks.append(arduino)

    py = _detect_python(path, rel)
    if py:
        stacks.append(py)

    node = _detect_nodejs(path, rel)
    if node:
        stacks.append(node)

    # Makefile: standalone only when no other stack detected here,
    # but merge its run/build targets into existing stacks if found
    make = _detect_makefile(path, rel)
    if make:
        if not stacks:
            stacks.append(make)
        else:
            for s in stacks:
                if not s.test_cmd and make.test_cmd:
                    s.test_cmd = make.test_cmd
                if not s.run_cmd and make.run_cmd:
                    s.run_cmd = make.run_cmd
                if not s.build_cmd and make.build_cmd:
                    s.build_cmd = make.build_cmd

    return stacks


def _deduplicate(stacks: list[StackProfile]) -> list[StackProfile]:
    """If a stack type appears at root AND in subdirs, drop the root one."""
    subdir_types = {s.stack_type for s in stacks if s.root != "."}
    return [s for s in stacks if not (s.root == "." and s.stack_type in subdir_types)]


# ── Python ────────────────────────────────────────────────────────────────────

def _detect_python(path: Path, rel: str) -> StackProfile | None:
    has_pyproject = (path / "pyproject.toml").exists()
    has_setup_py  = (path / "setup.py").exists()
    has_req       = (path / "requirements.txt").exists()
    has_pipfile   = (path / "Pipfile").exists()

    if not any([has_pyproject, has_setup_py, has_req, has_pipfile]):
        return None

    toml: dict = {}
    if has_pyproject:
        try:
            with (path / "pyproject.toml").open("rb") as fh:
                toml = tomllib.load(fh)
        except Exception:
            pass

    # Runner
    runner = _python_runner(path, toml)
    rp = f"{runner} run " if runner in ("uv", "poetry", "pipenv") else ""

    # Test
    test_cmd = _python_test(path, toml, rp)

    # Lint
    lint_cmd = _python_lint(path, toml, rp)

    # Syntax check (fast, project-wide)
    if (
        toml.get("tool", {}).get("ruff")
        or (path / "ruff.toml").exists()
        or (path / ".ruff.toml").exists()
    ):
        syntax_cmd = f"{rp}ruff check --select=E9,F821 ."
    else:
        syntax_cmd = f"{rp}python -m compileall -q ."

    # Run
    run_cmd = _python_run(path, toml, rp)

    return StackProfile(
        name=f"Python ({runner})",
        stack_type="python",
        root=rel,
        runner=runner,
        test_cmd=test_cmd,
        lint_cmd=lint_cmd,
        syntax_cmd=syntax_cmd,
        run_cmd=run_cmd,
    )


def _python_runner(path: Path, toml: dict) -> str:
    if (path / "uv.lock").exists() or toml.get("tool", {}).get("uv"):
        return "uv"
    if (path / "poetry.lock").exists() or toml.get("tool", {}).get("poetry"):
        return "poetry"
    if (path / "Pipfile.lock").exists():
        return "pipenv"
    return "pip"


def _python_test(path: Path, toml: dict, run_prefix: str) -> str | None:
    has_pytest_cfg = (
        bool(toml.get("tool", {}).get("pytest"))
        or (path / "pytest.ini").exists()
        or (path / "conftest.py").exists()
        or (path / "tests").is_dir()
        or bool(list(path.glob("test_*.py")))
        or bool(list(path.glob("tests/test_*.py")))
    )
    if has_pytest_cfg:
        return f"{run_prefix}pytest --tb=short -q"

    # Fallback: unittest discover if there's a tests dir
    if (path / "tests").is_dir():
        return f"{run_prefix}python -m unittest discover -q"

    return None


def _python_lint(path: Path, toml: dict, run_prefix: str) -> str | None:
    tool = toml.get("tool", {})
    if tool.get("ruff") or (path / "ruff.toml").exists() or (path / ".ruff.toml").exists():
        return f"{run_prefix}ruff check ."
    if (path / ".flake8").exists():
        return f"{run_prefix}flake8"
    if tool.get("pylint"):
        return f"{run_prefix}pylint ."
    if tool.get("mypy"):
        return f"{run_prefix}mypy ."
    return None


def _python_run(path: Path, toml: dict, run_prefix: str) -> str | None:
    scripts = toml.get("project", {}).get("scripts", {})
    if scripts:
        cmd = next(iter(scripts))
        return f"{run_prefix}{cmd}"
    if (path / "manage.py").exists():   # Django
        return f"{run_prefix}python manage.py runserver"
    if (path / "__main__.py").exists():
        return f"{run_prefix}python -m {path.name}"
    # FastAPI/uvicorn heuristic: look for app/main.py with "app = FastAPI()"
    for candidate in ("app/main.py", "main.py", "src/main.py"):
        p = path / candidate
        if p.exists():
            try:
                if "FastAPI" in p.read_text(encoding="utf-8", errors="replace"):
                    module = candidate.replace("/", ".").removesuffix(".py")
                    return f"{run_prefix}uvicorn {module}:app --reload"
            except OSError:
                pass
    return None


# ── Node.js ───────────────────────────────────────────────────────────────────

def _detect_nodejs(path: Path, rel: str) -> StackProfile | None:
    pkg_path = path / "package.json"
    if not pkg_path.exists():
        return None

    try:
        pkg: dict = json.loads(pkg_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    runner = _node_runner(path)
    scripts: dict[str, str] = pkg.get("scripts", {})

    test_cmd  = _node_test(scripts, runner)
    lint_cmd  = _node_lint(path, scripts, runner)
    syntax_cmd = _node_syntax(path, scripts, runner)
    run_cmd   = _node_run(scripts, runner)
    build_cmd = f"{runner} run build" if "build" in scripts else None

    return StackProfile(
        name=f"Node.js ({runner})",
        stack_type="nodejs",
        root=rel,
        runner=runner,
        test_cmd=test_cmd,
        lint_cmd=lint_cmd,
        syntax_cmd=syntax_cmd,
        run_cmd=run_cmd,
        build_cmd=build_cmd,
    )


def _node_runner(path: Path) -> str:
    if (path / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (path / "yarn.lock").exists():
        return "yarn"
    if (path / "bun.lockb").exists() or (path / "bun.lock").exists():
        return "bun"
    return "npm"


def _node_test(scripts: dict, runner: str) -> str | None:
    for key in ("test", "test:unit", "test:ci"):
        if key in scripts:
            return f"{runner} run {key}" if key != "test" else f"{runner} test"
    return None


def _node_lint(path: Path, scripts: dict, runner: str) -> str | None:
    for key in ("lint", "eslint", "lint:fix"):
        if key in scripts and "fix" not in key:
            return f"{runner} run {key}"
    # Biome
    if (path / "biome.json").exists() or (path / "biome.jsonc").exists():
        return f"{runner} exec biome lint ."
    # Raw eslint config
    for cfg in (".eslintrc", ".eslintrc.js", ".eslintrc.json", ".eslintrc.yaml", ".eslintrc.yml"):
        if (path / cfg).exists():
            return f"{runner} exec eslint ."
    return None


def _node_syntax(path: Path, scripts: dict, runner: str) -> str | None:
    for key in ("typecheck", "type-check", "ts:check", "tsc"):
        if key in scripts:
            return f"{runner} run {key}"
    if (path / "tsconfig.json").exists():
        return f"{runner} exec tsc --noEmit"
    return None


def _node_run(scripts: dict, runner: str) -> str | None:
    for key in ("dev", "start", "serve", "preview"):
        if key in scripts:
            return f"{runner} run {key}"
    return None


# ── Arduino / ESP32 ───────────────────────────────────────────────────────────

def _detect_arduino(path: Path, rel: str) -> StackProfile | None:
    has_pio      = (path / "platformio.ini").exists()
    has_ino      = bool(list(path.glob("*.ino"))) or bool(list(path.glob("src/*.ino")))
    has_cmake    = (path / "CMakeLists.txt").exists()
    has_sdkconfig = (path / "sdkconfig").exists()
    has_idf_comp = (path / "idf_component.yml").exists()
    has_main_cmake = (path / "main" / "CMakeLists.txt").exists()

    is_esp_idf = has_cmake and (has_sdkconfig or has_idf_comp or has_main_cmake)

    if not any([has_pio, has_ino, is_esp_idf]):
        return None

    if has_pio:
        return StackProfile(
            name="PlatformIO (Arduino/ESP32)",
            stack_type="arduino",
            root=rel,
            runner="pio",
            test_cmd="pio test",
            lint_cmd="pio check",
            syntax_cmd="pio run --target compiledb",
            run_cmd=None,
            build_cmd="pio run",
        )

    if is_esp_idf:
        return StackProfile(
            name="ESP-IDF",
            stack_type="arduino",
            root=rel,
            runner="idf.py",
            test_cmd=None,
            lint_cmd=None,
            syntax_cmd="idf.py build",
            run_cmd="idf.py flash && idf.py monitor",
            build_cmd="idf.py build",
        )

    # Plain Arduino CLI (.ino without platformio)
    return StackProfile(
        name="Arduino (arduino-cli)",
        stack_type="arduino",
        root=rel,
        runner="arduino-cli",
        test_cmd=None,
        lint_cmd=None,
        syntax_cmd="arduino-cli compile .",
        run_cmd="arduino-cli upload .",
        build_cmd="arduino-cli compile .",
    )


# ── Makefile ──────────────────────────────────────────────────────────────────

def _detect_makefile(path: Path, rel: str) -> StackProfile | None:
    makefile: Path | None = None
    for name in ("Makefile", "makefile", "GNUmakefile"):
        candidate = path / name
        if candidate.exists():
            makefile = candidate
            break
    if not makefile:
        return None

    try:
        content = makefile.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    targets = _makefile_targets(content)
    if not targets:
        return None

    def _pick(*names: str) -> str | None:
        return next((f"make {n}" for n in names if n in targets), None)

    test_cmd   = _pick("test", "tests", "check")
    lint_cmd   = _pick("lint", "flake8", "pylint")
    build_cmd  = _pick("build", "all", "compile")
    run_cmd    = _pick("run", "start", "serve")
    syntax_cmd = _pick("check", "verify") if not lint_cmd else None

    if not any([test_cmd, lint_cmd, build_cmd, run_cmd]):
        return None

    return StackProfile(
        name="Makefile",
        stack_type="makefile",
        root=rel,
        runner="make",
        test_cmd=test_cmd,
        lint_cmd=lint_cmd,
        syntax_cmd=syntax_cmd,
        run_cmd=run_cmd,
        build_cmd=build_cmd,
    )


def _makefile_targets(content: str) -> set[str]:
    return set(re.findall(r"^([a-zA-Z][a-zA-Z0-9_-]*)\s*:", content, re.MULTILINE))
