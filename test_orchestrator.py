import unittest
from unittest.mock import patch, MagicMock
import json
from pathlib import Path

# ... existing imports ...


class TestPrerequisites:
    """Test prerequisite PR checking functionality."""

    def test_check_prerequisites_no_config(self):
        """Test that prerequisite checking returns empty list when no config."""
        with patch("orchestrator.load_prerequisites_config", return_value={}):
            result = orchestrator.check_prerequisites({"id": "T1", "title": "Test"})
            assert result == []

    def test_check_prerequisites_disabled(self):
        """Test that prerequisite checking returns empty list when disabled."""
        config = {"prerequisites": {"check_before_review": False}}
        with patch("orchestrator.load_prerequisites_config", return_value=config):
            result = orchestrator.check_prerequisites({"id": "T1", "title": "Test"})
            assert result == []

    def test_check_prerequisites_from_task_metadata(self):
        """Test that prerequisite PRs are extracted from task metadata."""
        config = {"prerequisites": {"check_before_review": True}}
        task = {
            "id": "T1",
            "title": "Test",
            "prerequisite_prs": [123, 456]
        }
        
        # Mock subprocess to simulate unmerged PRs
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = json.dumps({"state": "OPEN"})
        
        with patch("orchestrator.load_prerequisites_config", return_value=config):
            with patch("subprocess.run", return_value=mock_result):
                result = orchestrator.check_prerequisites(task)
                assert result == [123, 456]

    def test_check_prerequisites_from_task_text(self):
        """Test that prerequisite PRs are extracted from task text."""
        config = {"prerequisites": {"check_before_review": True}}
        task = {
            "id": "T1",
            "title": "Fix issue related to PR#123 and #456",
            "description": ""
        }
        
        # Mock subprocess to simulate unmerged PRs
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = json.dumps({"state": "OPEN"})
        
        with patch("orchestrator.load_prerequisites_config", return_value=config):
            with patch("subprocess.run", return_value=mock_result):
                result = orchestrator.check_prerequisites(task)
                assert 123 in result
                assert 456 in result

    def test_check_prerequisites_merged_prs_excluded(self):
        """Test that merged PRs are not included in unmerged list."""
        config = {"prerequisites": {"check_before_review": True}}
        task = {
            "id": "T1",
            "title": "Test",
            "prerequisite_prs": [123, 456]
        }
        
        # Mock subprocess to simulate one merged, one open PR
        def mock_run(*args, **kwargs):
            mock_result = MagicMock()
            mock_result.returncode = 0
            if "123" in str(args):
                mock_result.stdout = json.dumps({"state": "MERGED"})
            else:
                mock_result.stdout = json.dumps({"state": "OPEN"})
            return mock_result
        
        with patch("orchestrator.load_prerequisites_config", return_value=config):
            with patch("subprocess.run", side_effect=mock_run):
                result = orchestrator.check_prerequisites(task)
                assert result == [456]

    def test_format_prerequisite_comment(self):
        """Test formatting of prerequisite PR comment."""
        comment = orchestrator.format_prerequisite_comment([123, 456], 1)
        assert "#123" in comment
        assert "#456" in comment
        assert "Cycle 1" in comment
        assert "Prerequisite PRs Not Yet Merged" in comment

    def test_format_prerequisite_comment_empty(self):
        """Test that empty prerequisite list returns empty string."""
        comment = orchestrator.format_prerequisite_comment([], 1)
        assert comment == ""


# ... existing tests ...
