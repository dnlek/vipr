"""Tests for tool-fix file context prioritization."""

import unittest

from orchestrator.__main__ import _prioritize_paths_for_tool_fix


class TestPrioritizePathsForToolFix(unittest.TestCase):
    def test_touched_files_first(self):
        mentioned = {"a.py", "b.py", "c.py", "d.py"}
        touched = ["c.py", "b.py"]
        r = _prioritize_paths_for_tool_fix(mentioned, touched, overflow_cap=5)
        assert r[:2] == ["c.py", "b.py"]
        assert set(r) <= mentioned

    def test_cap_when_no_overlap(self):
        mentioned = {f"f{i}.py" for i in range(30)}
        r = _prioritize_paths_for_tool_fix(mentioned, ["missing.py"], no_touch_cap=5)
        assert len(r) == 5

    def test_empty_mentioned(self):
        assert _prioritize_paths_for_tool_fix(set(), ["a.py"]) == []
