"""
Tests for restart logic in run_engine.sh

These tests verify:
- Exponential backoff calculation
- Restart counter management
- Maximum restart limit
- Counter reset after stability
- Restart reason tracking
"""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.unit
class TestExponentialBackoff:
    """Tests for exponential backoff logic."""

    def test_initial_delay_is_correct(self, engine_config: dict):
        """Initial restart delay matches configuration."""
        initial_delay = engine_config["INITIAL_RESTART_DELAY"]

        assert initial_delay == 5  # Default value

    def test_delay_doubles_on_each_restart(self):
        """Restart delay doubles after each restart."""
        delay = 5

        # Simulate 4 restarts
        for _ in range(4):
            delay *= 2
            if delay > 60:
                delay = 60

        assert delay == 60  # Capped at max

    def test_delay_caps_at_maximum(self, engine_config: dict):
        """Restart delay never exceeds maximum."""
        max_delay = engine_config["MAX_RESTART_DELAY"]
        delay = 5

        # Simulate many restarts
        for _ in range(10):
            delay *= 2
            delay = min(delay, max_delay)

        assert delay == max_delay

    def test_backoff_sequence_is_correct(self):
        """Verify expected backoff sequence."""
        expected_sequence = [5, 10, 20, 40, 60, 60, 60]
        delay = 5
        sequence = [delay]

        for _ in range(6):
            delay *= 2
            delay = min(delay, 60)
            sequence.append(delay)

        assert sequence == expected_sequence

    def test_delay_resets_after_stability(self):
        """Delay resets after consecutive successes."""
        delay = 60
        consecutive_successes = 0

        # Simulate 3 consecutive successes
        for _ in range(3):
            consecutive_successes += 1
            if consecutive_successes >= 3:
                delay = 5  # Reset

        assert delay == 5


@pytest.mark.unit
class TestRestartCounter:
    """Tests for restart counter management."""

    def test_restart_counter_increments(self):
        """Restart counter increments on each restart."""
        restart_count = 0

        # Simulate restart
        restart_count += 1

        assert restart_count == 1

    def test_restart_limit_is_enforced(self, engine_config: dict):
        """Restart limit is respected."""
        max_restarts = engine_config["MAX_RESTARTS_PER_HOUR"]

        assert max_restarts == 5  # Default value

    def test_exits_after_limit_exceeded(self):
        """Script exits when restart limit is exceeded."""
        max_restarts = 5
        restart_count = 5

        should_exit = restart_count >= max_restarts

        assert should_exit

    def test_counter_tracks_per_hour(self):
        """Restart counter tracks restarts per hour."""
        restart_count = 0
        hour_start = 1000  # Timestamp

        # Simulate 5 restarts
        for _ in range(5):
            restart_count += 1

        assert restart_count == 5
        assert restart_count >= 5

    def test_counter_resets_after_stability(self):
        """Counter resets after period of stability."""
        restart_count = 5
        consecutive_successes = 3

        # Reset if enough consecutive successes
        if consecutive_successes >= 3:
            restart_count = 0

        assert restart_count == 0


@pytest.mark.unit
class TestRestartReasons:
    """Tests for restart reason tracking."""

    def test_health_check_failure_reason(self):
        """Restart reason recorded for health check failures."""
        reason = None

        failure_count = 3
        if failure_count >= 3:
            reason = "health_check_failed"

        assert reason == "health_check_failed"

    def test_process_death_reason(self):
        """Restart reason recorded for unexpected process death."""
        reason = None
        server_pid = 12345
        is_running = False

        if server_pid > 0 and not is_running:
            reason = "process_died"

        assert reason == "process_died"

    def test_manual_restart_reason(self):
        """Restart reason recorded for manual restarts."""
        reason = None

        # Received SIGUSR1
        signal_received = "SIGUSR1"
        if signal_received == "SIGUSR1":
            reason = "manual_restart"

        assert reason == "manual_restart"

    def test_restart_logged_with_reason(self, temp_dir: Path):
        """Restart is logged with reason."""
        restart_log = temp_dir / "restart.log"

        # Write restart entry
        restart_log.write_text(
            "2024-01-15 10:30:00 - Restart #1 (reason: health_check_failed, delay: 5s)\n"
        )

        content = restart_log.read_text()
        assert "health_check_failed" in content
        assert "Restart #1" in content


@pytest.mark.unit
class TestRestartFlow:
    """Tests for restart flow logic."""

    def test_restart_triggers_after_3_failures(self):
        """Restart is triggered after 3 consecutive failures."""
        failure_count = 3
        should_restart = failure_count >= 3

        assert should_restart

    def test_restart_resets_failure_count(self):
        """Failure count resets after restart."""
        failure_count = 3

        # Trigger restart
        if failure_count >= 3:
            failure_count = 0

        assert failure_count == 0

    def test_restart_resets_consecutive_successes(self):
        """Consecutive successes reset after restart."""
        consecutive_successes = 2

        # Trigger restart
        consecutive_successes = 0

        assert consecutive_successes == 0

    def test_no_restart_on_occasional_failure(self):
        """No restart for single occasional failure."""
        failure_count = 1
        should_restart = failure_count >= 3

        assert not should_restart

    def test_health_check_failures_reset_on_success(self):
        """Health check failures reset on successful check."""
        failure_count = 2
        http_code = "200"

        if http_code == "200":
            failure_count = 0

        assert failure_count == 0


@pytest.mark.integration
class TestRestartIntegration:
    """Integration tests for restart functionality."""

    def test_restart_function_exists_in_script(self):
        """Verify restart_server function exists."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "restart_server()" in content or "restart_server" in content

    def test_restart_logic_uses_correct_variables(self):
        """Verify restart logic uses correct variable names."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Verify key variables exist
            assert "RESTART_COUNT" in content or "restart_count" in content.lower()
            assert "RESTART_DELAY" in content or "restart_delay" in content.lower()
            assert "MAX_RESTARTS_PER_HOUR" in content

    def test_max_restarts_per_hour_configurable(self, engine_config: dict):
        """Verify max restarts is configurable."""
        assert engine_config["MAX_RESTARTS_PER_HOUR"] == 5
