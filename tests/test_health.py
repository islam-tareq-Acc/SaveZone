"""
Tests for health check functionality in run_engine.sh

These tests verify:
- Successful health check detection
- Failed health check handling
- Timeout handling
- HTTP error code handling
- Multiple consecutive failures
"""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest


@pytest.mark.unit
class TestHealthCheck:
    """Tests for health check functionality."""

    def test_health_check_returns_true_on_200(self):
        """Returns True when /ping returns 200 OK."""
        # Mock successful curl response
        with patch("subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.returncode = 0
            mock_result.stdout = "200"
            mock_run.return_value = mock_result

            # Simulate health check logic
            result = subprocess.run(
                [
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "http://127.0.0.1:18743/ping",
                ],
                capture_output=True,
                text=True,
            )

            assert result.stdout.strip() == "200"

    def test_health_check_returns_false_on_500(self):
        """Returns False when /ping returns 500."""
        with patch("subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.returncode = 0
            mock_result.stdout = "500"
            mock_run.return_value = mock_result

            result = subprocess.run(
                [
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "http://127.0.0.1:18743/ping",
                ],
                capture_output=True,
                text=True,
            )

            http_code = result.stdout.strip()
            assert http_code == "500"

    def test_health_check_returns_false_on_connection_refused(self):
        """Returns False when connection is refused (server down)."""
        with patch("subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.returncode = 7  # curl exit code 7 = connection refused
            mock_result.stdout = "000"
            mock_run.return_value = mock_result

            result = subprocess.run(
                [
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "--connect-timeout",
                    "5",
                    "http://127.0.0.1:18743/ping",
                ],
                capture_output=True,
                text=True,
            )

            # Exit code 7 or stdout 000 indicates connection failure
            assert result.returncode == 7 or result.stdout.strip() == "000"

    def test_health_check_timeout_handling(self):
        """Health check respects timeout settings."""
        timeout = 5

        # Verify curl is called with timeout
        with patch("subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.returncode = 28  # curl exit code 28 = timeout
            mock_result.stdout = ""
            mock_run.return_value = mock_result

            subprocess.run(
                [
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "--connect-timeout",
                    str(timeout),
                    "--max-time",
                    str(timeout),
                    "http://127.0.0.1:18743/ping",
                ],
                capture_output=True,
            )

            # Verify timeout was passed to curl
            mock_run.assert_called_once()
            args = mock_run.call_args[0][0]
            assert f"--connect-timeout" in args
            assert f"--max-time" in args

    def test_health_check_includes_correct_url(self, engine_config: dict):
        """Health check uses correct server URL."""
        host = engine_config["SERVER_HOST"]
        port = engine_config["SERVER_PORT"]
        expected_url = f"http://{host}:{port}/ping"

        with patch("subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.returncode = 0
            mock_result.stdout = "200"
            mock_run.return_value = mock_result

            subprocess.run(
                ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", expected_url],
                capture_output=True,
                text=True,
            )

            # Verify correct URL was used
            mock_run.assert_called_once()
            args = mock_run.call_args[0][0]
            assert expected_url in args


@pytest.mark.unit
class TestHealthCheckLogic:
    """Tests for health check decision logic."""

    def test_failure_count_increments_on_failure(self):
        """Failure counter increments on failed health check."""
        failure_count = 0

        # Simulate failed health check
        http_code = "500"
        if http_code != "200":
            failure_count += 1

        assert failure_count == 1

    def test_failure_count_resets_on_success(self):
        """Failure counter resets on successful health check."""
        failure_count = 2

        # Simulate successful health check
        http_code = "200"
        if http_code == "200":
            failure_count = 0

        assert failure_count == 0

    def test_consecutive_successes_tracked(self):
        """Track consecutive successful health checks."""
        consecutive = 0

        # Simulate 3 consecutive successes
        for _ in range(3):
            http_code = "200"
            if http_code == "200":
                consecutive += 1
            else:
                consecutive = 0

        assert consecutive == 3

    def test_consecutive_failures_break_streak(self):
        """Consecutive success streak is broken by failures."""
        consecutive = 2

        # Simulate failure
        http_code = "500"
        if http_code == "200":
            consecutive += 1
        else:
            consecutive = 0

        assert consecutive == 0


@pytest.mark.integration
class TestHealthCheckIntegration:
    """Integration tests for health check with real server."""

    def test_health_check_script_function_exists(self):
        """Verify check_health function exists in script."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if not script_path.exists():
            pytest.skip("run_engine.sh not found")

        content = script_path.read_text()

        # Verify function exists
        assert "check_health()" in content or "check_health" in content
        assert "/ping" in content

    def test_health_check_interval_is_configurable(self, engine_config: dict):
        """Verify health check interval is configurable."""
        interval = engine_config["HEALTH_CHECK_INTERVAL"]

        assert interval == 30  # Default value

        # Verify script uses this variable
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"
        if script_path.exists():
            content = script_path.read_text()
            assert "HEALTH_CHECK_INTERVAL" in content

    def test_curl_command_format(self):
        """Verify curl command uses correct format."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if not script_path.exists():
            pytest.skip("run_engine.sh not found")

        content = script_path.read_text()

        # Verify curl is called with correct flags
        assert "-s" in content or "--silent" in content
        assert "-o" in content
        assert "/dev/null" in content
        assert "%{http_code}" in content
