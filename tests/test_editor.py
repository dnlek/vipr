import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator.editor import (
    EDIT_SPLIT_SYSTEM,
    _split_one_edit,
    apply_edits,
    split_large_edits,
)


class TestSplitLargeEdits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self.src = self.work_dir / "mod.py"
        self.src.write_text(
            "def foo():\n"
            "    x = 1\n"
            "    y = 2\n"
            "    return x + y\n"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_small_edits_pass_through_unchanged(self):
        edits = [{"path": "mod.py", "search": "x = 1", "replace": "x = 10"}]
        result = split_large_edits(edits, self.work_dir, max_lines=15)
        assert result == edits

    def test_disabled_when_max_lines_zero(self):
        big_search = "\n".join(f"line{i}" for i in range(30))
        edits = [{"path": "mod.py", "search": big_search, "replace": ""}]
        result = split_large_edits(edits, self.work_dir, max_lines=0)
        assert result == edits  # unchanged

    def test_large_edit_triggers_llm_split(self):
        big_search = "def foo():\n    x = 1\n    y = 2\n    return x + y"
        edits = [{"path": "mod.py", "search": big_search, "replace": "def foo():\n    return 0"}]
        split_result = [
            {"path": "mod.py", "search": "x = 1", "replace": "# removed"},
            {"path": "mod.py", "search": "return x + y", "replace": "return 0"},
        ]
        with patch("orchestrator.editor.ollama_chat_json", return_value=split_result):
            result = split_large_edits(edits, self.work_dir, max_lines=3)
        assert len(result) == 2
        assert result[0]["search"] == "x = 1"

    def test_falls_back_to_original_on_llm_failure(self):
        big_search = "def foo():\n    x = 1\n    y = 2\n    return x + y"
        edits = [{"path": "mod.py", "search": big_search, "replace": "def foo(): pass"}]
        with patch("orchestrator.editor.ollama_chat_json", return_value=None):
            result = split_large_edits(edits, self.work_dir, max_lines=3)
        assert len(result) == 1
        assert result[0]["search"] == big_search

    def test_falls_back_on_llm_returning_empty_list(self):
        big_search = "def foo():\n    x = 1\n    y = 2\n    return x + y"
        edits = [{"path": "mod.py", "search": big_search, "replace": "def foo(): pass"}]
        with patch("orchestrator.editor.ollama_chat_json", return_value=[]):
            result = split_large_edits(edits, self.work_dir, max_lines=3)
        assert len(result) == 1

    def test_small_edits_preserved_alongside_large(self):
        small_edit = {"path": "mod.py", "search": "x = 1", "replace": "x = 99"}
        big_search = "def foo():\n    x = 1\n    y = 2\n    return x + y"
        large_edit = {"path": "mod.py", "search": big_search, "replace": "def foo(): pass"}
        split_result = [{"path": "mod.py", "search": "y = 2", "replace": "y = 99"}]
        with patch("orchestrator.editor.ollama_chat_json", return_value=split_result):
            result = split_large_edits([small_edit, large_edit], self.work_dir, max_lines=3)
        assert small_edit in result
        assert large_edit not in result
        assert split_result[0] in result

    def test_missing_file_falls_back_to_original(self):
        edits = [{"path": "does_not_exist.py", "search": "a\nb\nc\nd", "replace": "x"}]
        result = split_large_edits(edits, self.work_dir, max_lines=3)
        assert result == edits


class TestSplitOneEdit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        (self.work_dir / "f.py").write_text("a = 1\nb = 2\nc = 3\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_returns_list_from_llm(self):
        splits = [{"path": "f.py", "search": "a = 1", "replace": "a = 10"}]
        with patch("orchestrator.editor.ollama_chat_json", return_value=splits):
            result = _split_one_edit(
                {"path": "f.py", "search": "a = 1\nb = 2", "replace": "a = 10\nb = 20"},
                self.work_dir,
            )
        assert result == splits

    def test_returns_empty_on_missing_file(self):
        result = _split_one_edit(
            {"path": "ghost.py", "search": "x\ny", "replace": "z"},
            self.work_dir,
        )
        assert result == []

    def test_returns_empty_on_non_list_llm_response(self):
        with patch("orchestrator.editor.ollama_chat_json", return_value={"oops": True}):
            result = _split_one_edit(
                {"path": "f.py", "search": "a = 1\nb = 2", "replace": "x"},
                self.work_dir,
            )
        assert result == []


class TestEditSplitSystemPrompt(unittest.TestCase):
    def test_prompt_mentions_small(self):
        assert "small" in EDIT_SPLIT_SYSTEM.lower() or "≤ 10" in EDIT_SPLIT_SYSTEM

    def test_prompt_requires_exact_verbatim(self):
        assert "EXACT verbatim" in EDIT_SPLIT_SYSTEM

    def test_prompt_mentions_logical_change(self):
        assert "logical" in EDIT_SPLIT_SYSTEM.lower()
