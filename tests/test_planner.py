import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config
from orchestrator.planner import _as_str_list, _parse_plan, plan_task


class TestAsStrList(unittest.TestCase):
    def test_list_of_strings(self):
        assert _as_str_list(["a", "b"]) == ["a", "b"]

    def test_list_with_empty_items_filtered(self):
        assert _as_str_list(["a", "", None, "b"]) == ["a", "b"]

    def test_non_list_returns_empty(self):
        assert _as_str_list(None) == []
        assert _as_str_list("path.py") == []
        assert _as_str_list(42) == []


class TestParsePlan(unittest.TestCase):
    def setUp(self):
        # Point WORK_DIR at a temp-like path that has no real files
        self._orig_work_dir = config.WORK_DIR
        config.WORK_DIR = Path("/nonexistent_lopr_test_dir")

    def tearDown(self):
        config.WORK_DIR = self._orig_work_dir

    def test_non_dict_returns_empty_plan(self):
        plan = _parse_plan(None)
        assert plan == {
            "steps": [],
            "files_to_touch": [],
            "new_files": [],
            "approach": "",
            "notes": "",
        }

    def test_non_dict_list_returns_empty_plan(self):
        plan = _parse_plan(["oops"])
        assert plan == {
            "steps": [],
            "files_to_touch": [],
            "new_files": [],
            "approach": "",
            "notes": "",
        }

    def test_valid_dict_parsed(self):
        result = {
            "files_to_touch": [],
            "new_files": ["new_module.py"],
            "approach": "add a helper",
            "notes": "keep it small",
        }
        plan = _parse_plan(result)
        assert plan["steps"] == []
        assert plan["approach"] == "add a helper"
        assert plan["notes"] == "keep it small"
        assert plan["new_files"] == ["new_module.py"]
        assert plan["files_to_touch"] == []  # nonexistent path filtered

    def test_nonexistent_files_filtered(self):
        result = {
            "files_to_touch": ["does_not_exist.py", "also_missing.py"],
            "new_files": [],
            "approach": "edit stuff",
            "notes": "",
        }
        plan = _parse_plan(result)
        assert plan["files_to_touch"] == []

    def test_existing_files_kept(self, tmp_path=None):
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            config.WORK_DIR = Path(tmpdir)
            existing = Path(tmpdir) / "real_file.py"
            existing.write_text("# hi")
            result = {
                "files_to_touch": ["real_file.py", "ghost.py"],
                "new_files": [],
                "approach": "fix it",
                "notes": "",
            }
            plan = _parse_plan(result)
            assert plan["files_to_touch"] == ["real_file.py"]

    def test_missing_keys_use_defaults(self):
        plan = _parse_plan({})
        assert plan["steps"] == []
        assert plan["files_to_touch"] == []
        assert plan["new_files"] == []
        assert plan["approach"] == ""
        assert plan["notes"] == ""

    def test_steps_parsed(self):
        plan = _parse_plan(
            {
                "steps": ["Search for foo", "Replace bar"],
                "files_to_touch": [],
                "new_files": [],
                "approach": "",
                "notes": "",
            }
        )
        assert plan["steps"] == ["Search for foo", "Replace bar"]


class TestPlanTask(unittest.TestCase):
    def setUp(self):
        self._orig_enabled = config.PLAN_ENABLED
        self._orig_plan_model = config.PLAN_MODEL
        self._orig_model = config.MODEL
        self._orig_work_dir = config.WORK_DIR
        self._orig_agent_tools = config.AGENT_TOOLS_ENABLED
        config.WORK_DIR = Path("/nonexistent_lopr_test_dir")
        # plan_task uses run_agent_loop when True; these tests mock ollama_chat_json only.
        config.AGENT_TOOLS_ENABLED = False

    def tearDown(self):
        config.PLAN_ENABLED = self._orig_enabled
        config.PLAN_MODEL = self._orig_plan_model
        config.MODEL = self._orig_model
        config.WORK_DIR = self._orig_work_dir
        config.AGENT_TOOLS_ENABLED = self._orig_agent_tools

    def test_disabled_returns_empty_plan(self):
        config.PLAN_ENABLED = False
        plan = plan_task({"title": "T", "description": "D"}, "")
        assert plan == {
            "steps": [],
            "files_to_touch": [],
            "new_files": [],
            "approach": "",
            "notes": "",
        }

    def test_uses_plan_model_when_set(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = "fast-model:7b"
        config.MODEL = "slow-model:32b"

        captured = {}

        def fake_chat_json(messages, temperature=0.2, max_tokens=8192, tag="llm", model=None):
            captured["model"] = model
            return {"files_to_touch": [], "new_files": [], "approach": "ok", "notes": ""}

        with patch("orchestrator.planner.ollama_chat_json", side_effect=fake_chat_json):
            plan_task({"title": "T", "description": "D"}, "")

        assert captured["model"] == "fast-model:7b"

    def test_falls_back_to_config_model(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""
        config.MODEL = "default-model:32b"

        captured = {}

        def fake_chat_json(messages, temperature=0.2, max_tokens=8192, tag="llm", model=None):
            captured["model"] = model
            return {"files_to_touch": [], "new_files": [], "approach": "ok", "notes": ""}

        with patch("orchestrator.planner.ollama_chat_json", side_effect=fake_chat_json):
            plan_task({"title": "T", "description": "D"}, "")

        # planner resolves PLAN_MODEL or MODEL before calling; config.MODEL is passed through
        assert captured["model"] == "default-model:32b"

    def test_llm_failure_returns_empty_plan(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""

        with patch("orchestrator.planner.ollama_chat_json", return_value=None):
            plan = plan_task({"title": "T", "description": "D"}, "")

        assert plan == {
            "steps": [],
            "files_to_touch": [],
            "new_files": [],
            "approach": "",
            "notes": "",
        }

    def test_repo_map_included_in_prompt(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""

        captured = {}

        def fake_chat_json(messages, **kwargs):
            captured["messages"] = messages
            return {"files_to_touch": [], "new_files": [], "approach": "x", "notes": ""}

        with patch("orchestrator.planner.ollama_chat_json", side_effect=fake_chat_json):
            plan_task({"title": "T", "description": "D"}, "## Repo Map\nfoo.py\n  def bar()")

        user_content = captured["messages"][-1]["content"]
        assert "## Repo Map" in user_content

    def test_approach_in_returned_plan(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""

        with patch(
            "orchestrator.planner.ollama_chat_json",
            return_value={
                "files_to_touch": [],
                "new_files": [],
                "approach": "refactor foo",
                "notes": "",
            },
        ):
            plan = plan_task({"title": "T", "description": "D"}, "")

        assert plan["steps"] == []
        assert plan["approach"] == "refactor foo"
