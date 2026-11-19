"""extract_json handles nested objects (e.g. tool calls) without greedy-regex failures."""

import unittest

from orchestrator.llm import extract_json


class TestExtractJson(unittest.TestCase):
    def test_nested_tool_call(self):
        raw = """{
  "tool": "get_code",
  "args": {
    "path": "orchestrator/config.py"
  }
}"""
        out = extract_json(raw)
        assert out == {"tool": "get_code", "args": {"path": "orchestrator/config.py"}}

    def test_nested_with_trailing_whitespace_and_text(self):
        raw = """Here you go:
{"tool": "search_file", "args": {"path": "a.py", "query": "def "}}
Thanks."""
        out = extract_json(raw)
        assert out["tool"] == "search_file"
        assert out["args"]["path"] == "a.py"

    def test_fenced_then_nested(self):
        raw = """```json
{"tool": "get_lines", "args": {"path": "x.py", "start": 1, "end": 5}}
```"""
        out = extract_json(raw)
        assert out["args"]["end"] == 5

    def test_repair_missing_opening_quote_on_first_key(self):
        """LLM typo: {tool": ...} instead of {"tool": ...}."""
        raw = '{tool": "get_code", "args": {"path": "lopr/cli.py"}}'
        out = extract_json(raw)
        assert out == {"tool": "get_code", "args": {"path": "lopr/cli.py"}}
