import json
import tempfile
import unittest
from pathlib import Path

from orchestrator.autodetect import (
    ProjectProfile,
    StackProfile,
    _deduplicate,
    detect_project,
)


def _write(root: Path, rel: str, content: str = "") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


# ── StackProfile helpers ──────────────────────────────────────────────────────

class TestStackProfileCycleTools(unittest.TestCase):
    def test_root_stack_no_prefix(self):
        s = StackProfile("Python (uv)", "python", ".", "uv", test_cmd="uv run pytest")
        tools = s.as_cycle_tools()
        assert len(tools) == 1
        assert tools[0]["command"] == "uv run pytest"
        assert tools[0]["name"] == "test:python"

    def test_subdir_stack_has_prefix(self):
        s = StackProfile("Node.js (npm)", "nodejs", "frontend", "npm", test_cmd="npm test")
        tools = s.as_cycle_tools()
        assert tools[0]["command"] == "cd frontend && npm test"
        assert tools[0]["name"] == "test:frontend"

    def test_lint_included(self):
        s = StackProfile("Python (uv)", "python", ".", "uv", lint_cmd="uv run ruff check .")
        tools = s.as_cycle_tools()
        assert any(t["name"] == "lint:python" for t in tools)

    def test_pio_test_gets_timeout(self):
        s = StackProfile("PlatformIO", "arduino", ".", "pio", test_cmd="pio test")
        tools = s.as_cycle_tools()
        assert tools[0].get("timeout") == 120

    def test_no_commands_returns_empty(self):
        s = StackProfile("Makefile", "makefile", ".", "make")
        assert s.as_cycle_tools() == []


class TestStackProfileSummary(unittest.TestCase):
    def test_one_line_summary_root(self):
        s = StackProfile("Python (uv)", "python", ".", "uv",
                         test_cmd="uv run pytest", lint_cmd="uv run ruff check .")
        line = s.one_line_summary()
        assert "Python (uv)" in line
        assert "test=" in line
        assert "lint=" in line
        assert "[./]" not in line  # no location for root

    def test_one_line_summary_subdir(self):
        s = StackProfile("Node.js (pnpm)", "nodejs", "frontend", "pnpm",
                         test_cmd="pnpm test", run_cmd="pnpm run dev")
        line = s.one_line_summary()
        assert "[frontend/]" in line


# ── ProjectProfile ────────────────────────────────────────────────────────────

class TestProjectProfile(unittest.TestCase):
    def _make(self, *roots: str) -> ProjectProfile:
        stacks = [StackProfile(f"S{r}", "python", r, "uv") for r in roots]
        return ProjectProfile(work_dir=Path("."), stacks=stacks)

    def test_is_monorepo_multiple_roots(self):
        assert self._make("backend", "frontend").is_monorepo

    def test_is_monorepo_single_subdir(self):
        assert self._make("backend").is_monorepo

    def test_is_not_monorepo_root_only(self):
        assert not self._make(".").is_monorepo

    def test_as_context_str_empty(self):
        p = ProjectProfile(work_dir=Path("."))
        assert p.as_context_str() == ""

    def test_as_context_str_has_header(self):
        s = StackProfile("Python (uv)", "python", ".", "uv", test_cmd="uv run pytest")
        p = ProjectProfile(work_dir=Path("."), stacks=[s])
        ctx = p.as_context_str()
        assert ctx.startswith("## Project Stack")
        assert "Python (uv)" in ctx

    def test_as_cycle_tools_aggregates(self):
        s1 = StackProfile("Python", "python", ".", "uv", test_cmd="uv run pytest")
        s2 = StackProfile("Node", "nodejs", "web", "npm", test_cmd="npm test")
        p = ProjectProfile(work_dir=Path("."), stacks=[s1, s2])
        tools = p.as_cycle_tools()
        names = [t["name"] for t in tools]
        assert "test:python" in names
        assert "test:web" in names


# ── Deduplication ─────────────────────────────────────────────────────────────

class TestDeduplicate(unittest.TestCase):
    def test_drops_root_when_subdir_has_same_type(self):
        root = StackProfile("Py root", "python", ".", "uv")
        sub  = StackProfile("Py sub",  "python", "backend", "uv")
        result = _deduplicate([root, sub])
        assert root not in result
        assert sub in result

    def test_keeps_root_when_no_subdir_conflict(self):
        root = StackProfile("Py root", "python", ".", "uv")
        result = _deduplicate([root])
        assert root in result

    def test_different_types_both_kept(self):
        py   = StackProfile("Py",   "python", ".", "uv")
        node = StackProfile("Node", "nodejs", ".", "npm")
        result = _deduplicate([py, node])
        assert py in result
        assert node in result


# ── Python detection ──────────────────────────────────────────────────────────

class TestDetectPython(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_uv_runner_from_lockfile(self):
        _write(self.d, "uv.lock")
        _write(self.d, "pyproject.toml", "[project]\nname='x'\n")
        p = detect_project(self.d)
        s = p.stacks[0]
        assert s.runner == "uv"
        assert "uv" in s.name

    def test_poetry_runner_from_lockfile(self):
        _write(self.d, "poetry.lock")
        _write(self.d, "pyproject.toml", "[tool.poetry]\nname='x'\n")
        p = detect_project(self.d)
        assert p.stacks[0].runner == "poetry"

    def test_pipenv_runner_from_lockfile(self):
        _write(self.d, "Pipfile.lock")
        _write(self.d, "Pipfile")
        p = detect_project(self.d)
        assert p.stacks[0].runner == "pipenv"

    def test_pip_runner_from_requirements(self):
        _write(self.d, "requirements.txt", "flask\n")
        p = detect_project(self.d)
        assert p.stacks[0].runner == "pip"

    def test_pytest_from_conftest(self):
        _write(self.d, "requirements.txt")
        _write(self.d, "conftest.py")
        p = detect_project(self.d)
        assert p.stacks[0].test_cmd is not None
        assert "pytest" in p.stacks[0].test_cmd

    def test_pytest_from_tests_dir(self):
        _write(self.d, "requirements.txt")
        _write(self.d, "tests/test_foo.py")
        p = detect_project(self.d)
        assert "pytest" in p.stacks[0].test_cmd

    def test_ruff_lint_from_config(self):
        _write(self.d, "pyproject.toml", "[tool.ruff]\nline-length=88\n")
        p = detect_project(self.d)
        assert p.stacks[0].lint_cmd is not None
        assert "ruff" in p.stacks[0].lint_cmd

    def test_fastapi_run_cmd_heuristic(self):
        _write(self.d, "requirements.txt", "fastapi\nuvicorn\n")
        _write(self.d, "main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
        p = detect_project(self.d)
        assert p.stacks[0].run_cmd is not None
        assert "uvicorn" in p.stacks[0].run_cmd

    def test_no_python_files_returns_no_python_stack(self):
        _write(self.d, "README.md", "hello")
        p = detect_project(self.d)
        assert all(s.stack_type != "python" for s in p.stacks)


# ── Node.js detection ─────────────────────────────────────────────────────────

class TestDetectNodejs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _pkg(self, scripts: dict | None = None) -> None:
        pkg = {"name": "app", "version": "1.0.0", "scripts": scripts or {}}
        _write(self.d, "package.json", json.dumps(pkg))

    def test_pnpm_runner(self):
        self._pkg({"test": "jest", "build": "tsc"})
        _write(self.d, "pnpm-lock.yaml")
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.runner == "pnpm"

    def test_yarn_runner(self):
        self._pkg({"test": "jest"})
        _write(self.d, "yarn.lock")
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.runner == "yarn"

    def test_bun_runner(self):
        self._pkg({"test": "bun test"})
        _write(self.d, "bun.lockb")
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.runner == "bun"

    def test_npm_fallback(self):
        self._pkg({"test": "jest"})
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.runner == "npm"

    def test_test_cmd_from_scripts(self):
        self._pkg({"test": "jest --coverage"})
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.test_cmd == "npm test"

    def test_lint_cmd_from_scripts(self):
        self._pkg({"lint": "eslint src/"})
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.lint_cmd == "npm run lint"

    def test_tsconfig_syntax_check(self):
        self._pkg({})
        _write(self.d, "tsconfig.json", '{"compilerOptions":{}}')
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.syntax_cmd is not None
        assert "tsc" in s.syntax_cmd

    def test_run_cmd_prefers_dev_script(self):
        self._pkg({"dev": "vite", "start": "node server.js"})
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert "dev" in s.run_cmd

    def test_build_cmd_from_scripts(self):
        self._pkg({"build": "tsc -p tsconfig.json"})
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "nodejs")
        assert s.build_cmd is not None
        assert "build" in s.build_cmd


# ── Arduino detection ─────────────────────────────────────────────────────────

class TestDetectArduino(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_platformio_detection(self):
        _write(self.d, "platformio.ini", "[env:esp32dev]\nplatform=espressif32\n")
        p = detect_project(self.d)
        s = next(s for s in p.stacks if s.stack_type == "arduino")
        assert s.runner == "pio"
        assert s.test_cmd == "pio test"
        assert s.build_cmd == "pio run"

    def test_esp_idf_detection(self):
        _write(self.d, "CMakeLists.txt", "cmake_minimum_required(VERSION 3.16)\n")
        _write(self.d, "main/CMakeLists.txt", "idf_component_register(SRCS \"main.c\")\n")
        p = detect_project(self.d)
        s = next((s for s in p.stacks if s.stack_type == "arduino"), None)
        assert s is not None
        assert s.runner == "idf.py"

    def test_plain_ino_detection(self):
        _write(self.d, "sketch.ino", "void setup(){} void loop(){}\n")
        p = detect_project(self.d)
        s = next((s for s in p.stacks if s.stack_type == "arduino"), None)
        assert s is not None
        assert s.runner == "arduino-cli"


# ── Makefile detection ────────────────────────────────────────────────────────

class TestDetectMakefile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_standalone_makefile_with_test_target(self):
        _write(self.d, "Makefile", "test:\n\tpython -m pytest\nbuild:\n\tgo build\n")
        p = detect_project(self.d)
        s = next((s for s in p.stacks if s.stack_type == "makefile"), None)
        assert s is not None
        assert s.test_cmd == "make test"
        assert s.build_cmd == "make build"

    def test_makefile_merges_into_python(self):
        _write(self.d, "requirements.txt")
        _write(self.d, "Makefile", "run:\n\tpython app.py\n")
        p = detect_project(self.d)
        py = next((s for s in p.stacks if s.stack_type == "python"), None)
        assert py is not None
        assert py.run_cmd == "make run"
        # No standalone makefile stack when merged
        assert not any(s.stack_type == "makefile" for s in p.stacks)

    def test_makefile_no_useful_targets_ignored(self):
        _write(self.d, "Makefile", ".PHONY: clean\nclean:\n\trm -rf *.o\n")
        p = detect_project(self.d)
        assert not any(s.stack_type == "makefile" for s in p.stacks)


# ── Full detect_project integration ──────────────────────────────────────────

class TestDetectProject(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_dir_returns_empty_profile(self):
        p = detect_project(self.d)
        assert p.stacks == []
        assert not p.is_monorepo

    def test_monorepo_detects_subdirs(self):
        # backend: Python
        _write(self.d, "backend/requirements.txt")
        _write(self.d, "backend/conftest.py")
        # frontend: Node.js
        pkg = {"name": "web", "scripts": {"test": "jest"}}
        _write(self.d, "frontend/package.json", json.dumps(pkg))
        p = detect_project(self.d)
        types = {s.stack_type for s in p.stacks}
        assert "python" in types
        assert "nodejs" in types
        assert p.is_monorepo

    def test_deduplication_in_monorepo(self):
        # root Python + backend Python → root should be dropped
        _write(self.d, "pyproject.toml", "[project]\nname='root'\n")
        _write(self.d, "backend/pyproject.toml", "[project]\nname='api'\n")
        p = detect_project(self.d)
        py_stacks = [s for s in p.stacks if s.stack_type == "python"]
        assert all(s.root != "." for s in py_stacks)

    def test_skip_dirs_not_scanned(self):
        # node_modules at root level should not generate Node stack
        pkg = {"name": "dep", "scripts": {"test": "jest"}}
        _write(self.d, "node_modules/some-pkg/package.json", json.dumps(pkg))
        p = detect_project(self.d)
        assert not any(s.stack_type == "nodejs" for s in p.stacks)
