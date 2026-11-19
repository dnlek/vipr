"""
Agent tool registry: one module per tool under ``orchestrator.tools``.

Public API matches the former ``orchestrator.tools`` single-module package.
"""

from orchestrator.tools._constants import ASK_TOOLS, IMPLEMENT_TOOLS, PLAN_TOOLS, REVIEW_TOOLS
from orchestrator.tools.dispatch import build_tools_prompt, execute_tool
from orchestrator.tools.registry import TOOL_REGISTRY
from orchestrator.tools.summarize import (
    parse_linter_issues,
    parse_test_failures,
    summarize_linter_results,
    summarize_test_results,
)

__all__ = [
    "ASK_TOOLS",
    "IMPLEMENT_TOOLS",
    "PLAN_TOOLS",
    "REVIEW_TOOLS",
    "TOOL_REGISTRY",
    "build_tools_prompt",
    "execute_tool",
    "parse_linter_issues",
    "parse_test_failures",
    "summarize_linter_results",
    "summarize_test_results",
]
