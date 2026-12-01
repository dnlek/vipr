import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config
from orchestrator.planner import (
    _as_str_list,
    _empty_plan,
    _parse_plan,
    is_answer_question_intent,
    plan_task,
)

_EMPTY_EXPECT = {"intent": "", "summary": "", "targets": [], "context_chunks": []}


class TestIsAnswerQuestionIntent(unittest.TestCase):
    def test_canonical_and_aliases(self):
        assert is_answer_question_intent("answer_question")
        assert is_answer_question_intent("ANSWER_QUESTION")
        assert is_answer_question_intent("answer-question")
        assert is_answer_question_intent("qa")
        assert is_answer_question_intent("ask_only")
        assert not is_answer_question_intent("modify_code")
        assert not is_answer_question_intent("")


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
        self._orig_work_dir = config.WORK_DIR
        config.WORK_DIR = Path("/nonexistent_vipr_test_dir")

    def tearDown(self):
        config.WORK_DIR = self._orig_work_dir

    def test_non_dict_returns_empty_plan(self):
        plan = _parse_plan(None)
        assert plan == _EMPTY_EXPECT

    def test_non_dict_list_returns_empty_plan(self):
        plan = _parse_plan(["oops"])
        assert plan == _EMPTY_EXPECT

    def test_valid_targets_and_context(self):
        result = {
            "intent": "modify_code",
            "summary": "Add division",
            "targets": [
                {
                    "path": "math/div.py",
                    "action": "create",
                    "instructions": ["Add divide()"],
                }
            ],
            "context_chunks": [{"path": "math/add.py", "chunk_index": 0}],
        }
        plan = _parse_plan(result)
        assert plan["intent"] == "modify_code"
        assert plan["summary"] == "Add division"
        assert len(plan["targets"]) == 1
        assert plan["targets"][0]["path"] == "math/div.py"
        assert plan["targets"][0]["action"] == "create"
        assert plan["targets"][0]["instructions"] == ["Add divide()"]
        assert plan["context_chunks"] == [{"path": "math/add.py", "chunk_index": 0}]

    def test_update_target_dropped_when_file_missing(self):
        result = {
            "intent": "modify_code",
            "summary": "x",
            "targets": [
                {"path": "missing.py", "action": "update", "instructions": ["noop"]},
            ],
            "context_chunks": [],
        }
        plan = _parse_plan(result)
        assert plan["targets"] == []

    def test_existing_file_kept_for_update(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            config.WORK_DIR = Path(tmpdir)
            (Path(tmpdir) / "real.py").write_text("# hi", encoding="utf-8")
            result = {
                "intent": "modify_code",
                "summary": "fix",
                "targets": [
                    {"path": "real.py", "action": "update", "instructions": ["touch file"]},
                ],
                "context_chunks": [],
            }
            plan = _parse_plan(result)
            assert len(plan["targets"]) == 1
            assert plan["targets"][0]["path"] == "real.py"

    def test_missing_keys_use_defaults(self):
        plan = _parse_plan({})
        assert plan["intent"] == "modify_code"
        assert plan["summary"] == ""
        assert plan["targets"] == []
        assert plan["context_chunks"] == []

    def test_answer_question_intent_preserved(self):
        plan = _parse_plan(
            {
                "intent": "answer_question",
                "summary": "Explain logging",
                "targets": [],
                "context_chunks": [],
            }
        )
        assert plan["intent"] == "answer_question"
        assert plan["summary"] == "Explain logging"

    def test_invalid_action_normalized_to_update(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            config.WORK_DIR = Path(tmpdir)
            (Path(tmpdir) / "a.py").write_text("#", encoding="utf-8")
            result = {
                "intent": "modify_code",
                "summary": "s",
                "targets": [{"path": "a.py", "action": "nope", "instructions": ["x"]}],
                "context_chunks": [],
            }
            plan = _parse_plan(result)
            assert plan["targets"][0]["action"] == "update"

    def test_instructions_from_string(self):
        result = {
            "intent": "modify_code",
            "summary": "s",
            "targets": [{"path": "a.py", "action": "create", "instructions": "single line"}],
            "context_chunks": [],
        }
        plan = _parse_plan(result)
        assert plan["targets"][0]["instructions"] == ["single line"]


class TestPlanTask(unittest.TestCase):
    def setUp(self):
        self._orig_enabled = config.PLAN_ENABLED
        self._orig_plan_model = config.PLAN_MODEL
        self._orig_model = config.MODEL
        self._orig_work_dir = config.WORK_DIR
        self._orig_agent_tools = config.AGENT_TOOLS_ENABLED
        config.WORK_DIR = Path("/nonexistent_vipr_test_dir")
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
        assert plan == _EMPTY_EXPECT

    def test_uses_plan_model_when_set(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = "fast-model:7b"
        config.MODEL = "slow-model:32b"

        captured = {}

        def fake_chat_json(
            messages, temperature=0.2, max_tokens=8192, tag="llm", model=None, **kwargs
        ):
            captured["model"] = model
            return {
                "intent": "modify_code",
                "summary": "ok",
                "targets": [],
                "context_chunks": [],
            }

        with patch("orchestrator.planner.ollama_chat_json", side_effect=fake_chat_json):
            plan_task({"title": "T", "description": "D"}, "")

        assert captured["model"] == "fast-model:7b"

    def test_falls_back_to_config_model(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""
        config.MODEL = "default-model:32b"

        captured = {}

        def fake_chat_json(
            messages, temperature=0.2, max_tokens=8192, tag="llm", model=None, **kwargs
        ):
            captured["model"] = model
            return {
                "intent": "modify_code",
                "summary": "ok",
                "targets": [],
                "context_chunks": [],
            }

        with patch("orchestrator.planner.ollama_chat_json", side_effect=fake_chat_json):
            plan_task({"title": "T", "description": "D"}, "")

        assert captured["model"] == "default-model:32b"

    def test_llm_failure_returns_empty_plan(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""

        with patch("orchestrator.planner.ollama_chat_json", return_value=None):
            plan = plan_task({"title": "T", "description": "D"}, "")

        assert plan == _EMPTY_EXPECT

    def test_repo_map_included_in_prompt(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""

        captured = {}

        def fake_chat_json(messages, **kwargs):
            captured["messages"] = messages
            return {
                "intent": "modify_code",
                "summary": "x",
                "targets": [],
                "context_chunks": [],
            }

        with patch("orchestrator.planner.ollama_chat_json", side_effect=fake_chat_json):
            plan_task({"title": "T", "description": "D"}, "## Repo Map\nfoo.py\n  def bar()")

        user_content = captured["messages"][-1]["content"]
        assert "## Repo Map" in user_content

    def test_summary_in_returned_plan(self):
        config.PLAN_ENABLED = True
        config.PLAN_MODEL = ""

        with patch(
            "orchestrator.planner.ollama_chat_json",
            return_value={
                "intent": "refactor",
                "summary": "refactor foo",
                "targets": [],
                "context_chunks": [],
            },
        ):
            plan = plan_task({"title": "T", "description": "D"}, "")

        assert plan["summary"] == "refactor foo"
        assert plan["intent"] == "refactor"


class TestEmptyPlan(unittest.TestCase):
    def test_empty_plan_returns_fresh_lists(self):
        a = _empty_plan()
        b = _empty_plan()
        a["targets"].append({"path": "x"})
        assert b["targets"] == []
