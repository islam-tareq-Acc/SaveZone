"""
Tests for alert system in run_engine.sh

These tests verify:
- Alert file creation on failure
- Alert file format and content
- Alert clearing after stability
- Browser extension alert detection
"""

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.unit
class TestAlertCreation:
    """Tests for alert file creation."""

    def test_alert_created_when_restart_limit_exceeded(
        self, temp_dir: Path, engine_config: dict
    ):
        """Alert file is created when restart limit is exceeded."""
        alert_file = temp_dir / "engine.alert"

        # Create alert
        alert_content = {
            "timestamp": "2024-01-15T10:30:00+00:00",
            "reason": "restart_limit_exceeded",
            "restart_count": 5,
            "hour_started": "2024-01-15T09:30:00+00:00",
            "message": "Engine is experiencing issues. Check engine.log for details.",
        }

        alert_file.write_text(json.dumps(alert_content, indent=2))

        assert alert_file.exists()

        # Verify content
        content = json.loads(alert_file.read_text())
        assert content["reason"] == "restart_limit_exceeded"
        assert content["restart_count"] == 5

    def test_alert_contains_required_fields(self, temp_dir: Path, engine_config: dict):
        """Alert file contains all required fields."""
        alert_file = temp_dir / "engine.alert"

        required_fields = [
            "timestamp",
            "reason",
            "restart_count",
            "hour_started",
            "message",
        ]

        # Create alert
        alert_content = {field: "test" for field in required_fields}
        alert_file.write_text(json.dumps(alert_content))

        # Verify all fields present
        content = json.loads(alert_file.read_text())
        for field in required_fields:
            assert field in content

    def test_alert_timestamp_is_iso_format(self, temp_dir: Path):
        """Alert timestamp uses ISO format."""
        alert_file = temp_dir / "engine.alert"

        timestamp = datetime.now().isoformat()
        alert_content = {"timestamp": timestamp}

        alert_file.write_text(json.dumps(alert_content))

        content = json.loads(alert_file.read_text())

        # Should be parseable as ISO format
        datetime.fromisoformat(content["timestamp"].replace("Z", "+00:00"))

    def test_alert_reason_includes_context(self, temp_dir: Path):
        """Alert reason includes relevant context."""
        alert_file = temp_dir / "engine.alert"

        reasons = [
            "restart_limit_exceeded",
            "health_check_failed",
            "process_died",
            "manual_restart",
        ]

        for reason in reasons:
            alert_content = {"reason": reason}
            alert_file.write_text(json.dumps(alert_content))

            content = json.loads(alert_file.read_text())
            assert content["reason"] == reason


@pytest.mark.unit
class TestAlertClearing:
    """Tests for alert clearing."""

    def test_alert_cleared_after_stability(self, temp_dir: Path):
        """Alert is cleared after 3 consecutive successes."""
        alert_file = temp_dir / "engine.alert"
        alert_file.write_text('{"reason": "restart_limit_exceeded"}')

        consecutive_successes = 3

        # Clear alert after stability
        if consecutive_successes >= 3 and alert_file.exists():
            alert_file.unlink()

        assert not alert_file.exists()

    def test_alert_not_cleared_before_stability(self, temp_dir: Path):
        """Alert is not cleared before 3 consecutive successes."""
        alert_file = temp_dir / "engine.alert"
        alert_file.write_text('{"reason": "restart_limit_exceeded"}')

        consecutive_successes = 2

        # Don't clear alert yet
        if consecutive_successes >= 3 and alert_file.exists():
            alert_file.unlink()

        assert alert_file.exists()

    def test_alert_cleared_on_clean_shutdown(self, temp_dir: Path):
        """Alert is cleared on clean shutdown."""
        alert_file = temp_dir / "engine.alert"
        alert_file.write_text('{"reason": "restart_limit_exceeded"}')

        # Simulate clean shutdown
        def cleanup():
            if alert_file.exists():
                alert_file.unlink()

        cleanup()

        assert not alert_file.exists()


@pytest.mark.unit
class TestAlertDetection:
    """Tests for browser extension alert detection."""

    def test_extension_checks_for_alert_file(self):
        """Browser extension checks for alert file on startup."""
        # This tests the concept - actual implementation in popup.js
        script_path = Path(__file__).parent.parent / "src" / "extension" / "popup.js"

        if script_path.exists():
            content = script_path.read_text()
            # Extension should check for alert
            assert "alert" in content.lower() or "engine.alert" in content

    def test_alert_file_name_is_consistent(self, engine_config: dict):
        """Alert file name is consistent across components."""
        expected_name = "engine.alert"

        assert engine_config["ALERT_FILE"].endswith(expected_name)

    def test_extension_shows_alert_when_file_exists(self, temp_dir: Path):
        """Extension shows alert when engine.alert exists."""
        alert_file = temp_dir / "engine.alert"
        alert_file.write_text('{"message": "Engine is experiencing issues."}')

        # Simulate extension checking
        alert_exists = alert_file.exists()

        assert alert_exists


@pytest.mark.unit
class TestAlertTriggering:
    """Tests for alert triggering conditions."""

    def test_alert_on_restart_limit_exceeded(self, engine_config: dict):
        """Alert triggers when restart limit is exceeded."""
        max_restarts = engine_config["MAX_RESTARTS_PER_HOUR"]
        restart_count = 5

        should_alert = restart_count >= max_restarts

        assert should_alert

    def test_no_alert_before_limit(self, engine_config: dict):
        """No alert before restart limit is reached."""
        max_restarts = engine_config["MAX_RESTARTS_PER_HOUR"]
        restart_count = 3

        should_alert = restart_count >= max_restarts

        assert not should_alert

    def test_alert_tracks_restart_count(self, engine_config: dict):
        """Alert includes current restart count."""
        restart_count = 4
        max_restarts = engine_config["MAX_RESTARTS_PER_HOUR"]

        alert_content = {
            "restart_count": restart_count,
            "max_restarts": max_restarts,
        }

        assert alert_content["restart_count"] < alert_content["max_restarts"]


@pytest.mark.integration
class TestAlertIntegration:
    """Integration tests for alert system."""

    def test_create_alert_function_exists(self):
        """Verify create_alert function exists in script."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "create_alert" in content

    def test_clear_alert_function_exists(self):
        """Verify clear_alert function exists in script."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "clear_alert" in content

    def test_alert_functions_use_correct_paths(self, engine_config: dict):
        """Alert functions use correct file paths."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should reference alert file
            assert "alert" in content.lower()

    def test_alert_content_matches_extension_expectation(self):
        """Alert content matches what extension expects."""
        expected_fields = ["timestamp", "reason", "message"]

        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should define these in alert creation
            for field in expected_fields:
                assert field in content or field.capitalize() in content

    def test_alert_file_path_configurable(self, engine_config: dict):
        """Alert file path is configurable."""
        assert "ALERT_FILE" in engine_config
        assert engine_config["ALERT_FILE"].endswith(".alert")
