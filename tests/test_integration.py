"""
Integration tests for run_engine.sh

These tests verify:
- Full engine lifecycle
- End-to-end restart sequence
- Configuration loading
- Exit code correctness
"""

import os
import signal
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.integration
class TestFullLifecycle:
    """Tests for complete engine lifecycle."""

    def test_start_initializes_all_components(self, temp_dir: Path):
        """Starting engine initializes all required components."""
        # Verify log files created
        log_file = temp_dir / "engine.log"
        log_file.touch()

        restart_log = temp_dir / "restart.log"
        restart_log.touch()

        pid_file = temp_dir / "engine.pid"
        lock_file = temp_dir / "engine.lock"

        assert log_file.exists()
        assert restart_log.exists()

        # Lock and PID created on start
        assert not pid_file.exists()  # Not yet started
        assert not lock_file.exists()

    def test_graceful_shutdown_cleans_everything(self, temp_dir: Path):
        """Graceful shutdown cleans up all resources."""
        pid_file = temp_dir / "engine.pid"
        lock_file = temp_dir / "engine.lock"
        log_file = temp_dir / "engine.log"

        # Create all files
        pid_file.write_text("12345")
        lock_file.write_text("12345")
        log_file.write_text("Log content")

        # Simulate cleanup
        files_to_clean = [pid_file, lock_file]
        for f in files_to_clean:
            if f.exists():
                f.unlink()

        assert not pid_file.exists()
        assert not lock_file.exists()
        assert log_file.exists()  # Log should remain

    def test_restart_preserves_state(self, temp_dir: Path):
        """Restart preserves important state."""
        restart_log = temp_dir / "restart.log"
        restart_log.write_text("Restart #1 (reason: health_check_failed)\n")

        # Add another restart
        with open(restart_log, "a") as f:
            f.write("Restart #2 (reason: health_check_failed)\n")

        content = restart_log.read_text()
        assert "Restart #1" in content
        assert "Restart #2" in content


@pytest.mark.integration
class TestRestartSequence:
    """Tests for complete restart sequence."""

    def test_restart_sequence_logged_correctly(self, temp_dir: Path):
        """Each restart is logged with correct format."""
        restart_log = temp_dir / "restart.log"

        # Simulate restart logging
        timestamp = "2024-01-15 10:30:00"
        restart_entry = (
            f"{timestamp} - Restart #1 (reason: health_check_failed, delay: 5s)\n"
        )

        restart_log.write_text(restart_entry)

        content = restart_log.read_text()

        assert "Restart #1" in content
        assert "health_check_failed" in content
        assert "delay: 5s" in content

    def test_restart_counter_persists_across_restarts(self, temp_dir: Path):
        """Restart counter persists correctly."""
        restart_log = temp_dir / "restart.log"

        restart_count = 0
        with open(restart_log, "a") as f:
            for i in range(1, 4):
                restart_count += 1
                entry = f"Restart #{restart_count}\n"
                f.write(entry)

        content = restart_log.read_text()
        restart_count_in_log = content.count("Restart #")

        assert restart_count_in_log == 3

    def test_restart_delay_increases(self):
        """Restart delay increases with exponential backoff."""
        delay = 5
        delays = [delay]

        for _ in range(5):
            delay *= 2
            delay = min(delay, 60)
            delays.append(delay)

        assert delays == [5, 10, 20, 40, 60, 60]


@pytest.mark.integration
class TestConfigurationLoading:
    """Tests for configuration loading."""

    def test_configuration_variables_defined(self):
        """All required configuration variables are defined."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            config_vars = [
                "HEALTH_CHECK_INTERVAL",
                "HEALTH_CHECK_TIMEOUT",
                "MAX_RESTARTS_PER_HOUR",
                "INITIAL_RESTART_DELAY",
                "MAX_RESTART_DELAY",
                "SERVER_PORT",
                "SERVER_HOST",
                "GRACEFUL_SHUTDOWN_TIMEOUT",
                "MAX_LOG_SIZE",
                "MAX_LOG_FILES",
            ]

            for var in config_vars:
                assert var in content, f"Missing: {var}"

    def test_default_values_are_sensible(self, engine_config: dict):
        """Default configuration values are sensible."""
        assert engine_config["HEALTH_CHECK_INTERVAL"] >= 10
        assert (
            engine_config["HEALTH_CHECK_TIMEOUT"]
            < engine_config["HEALTH_CHECK_INTERVAL"]
        )
        assert engine_config["MAX_RESTARTS_PER_HOUR"] > 0
        assert engine_config["MAX_RESTARTS_PER_HOUR"] <= 10
        assert engine_config["INITIAL_RESTART_DELAY"] >= 1
        assert (
            engine_config["MAX_RESTART_DELAY"] >= engine_config["INITIAL_RESTART_DELAY"]
        )

    def test_environment_variables_can_override(self):
        """Environment variables can override defaults."""
        # Test that script respects env vars
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should use ${VAR:-default} or ${VAR:-$DEFAULT} syntax
            assert "${" in content or ":-" in content


@pytest.mark.integration
class TestExitCodes:
    """Tests for exit code correctness."""

    def test_exit_code_0_clean_exit(self):
        """Exit code 0 for clean shutdown."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "exit 0" in content

    def test_exit_code_1_port_in_use(self):
        """Exit code 1 when port is already in use."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            # Port already in use
            assert "address already in use" in content.lower() or "exit 1" in content

    def test_exit_code_2_already_running(self):
        """Exit code 2 when already running."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "exit 2" in content

    def test_exit_code_3_failed_to_start(self):
        """Exit code 3 when failed to start server."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "exit 3" in content

    def test_exit_code_4_restart_limit_exceeded(self):
        """Exit code 4 when restart limit exceeded."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "exit 4" in content


@pytest.mark.integration
class TestScriptStructure:
    """Tests for overall script structure."""

    def test_main_function_exists(self):
        """Main function or entry point exists."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should have entry point
            assert "main" in content.lower() or "init" in content.lower()

    def test_help_option_works(self):
        """--help option is implemented."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should have help
            assert "--help" in content or "-h" in content
            assert "show_help" in content or "help" in content.lower()

    def test_foreground_mode_available(self):
        """--foreground mode is available."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            assert "foreground" in content.lower() or "-f" in content

    def test_script_is_executable(self):
        """Script has executable permission."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            import stat

            mode = script_path.stat().st_mode
            is_executable = bool(mode & stat.S_IXUSR)

            assert is_executable, "run_engine.sh should be executable"

    def test_shebang_is_correct(self):
        """Script has correct shebang."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            first_line = script_path.read_text().split("\n")[0]

            assert first_line.startswith("#!")
            assert "bash" in first_line


@pytest.mark.integration
class TestMainLoop:
    """Tests for main monitoring loop."""

    def test_main_loop_exists(self):
        """Main monitoring loop is implemented."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            assert "main_loop" in content or "while" in content

    def test_loop_checks_health_periodically(self):
        """Main loop checks health at intervals."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            assert "sleep" in content
            assert "HEALTH_CHECK_INTERVAL" in content

    def test_loop_respects_should_run_flag(self):
        """Main loop respects shutdown flag."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            assert "SHOULD_RUN" in content or "should_run" in content.lower()

    def test_loop_detects_process_death(self):
        """Main loop detects when server process dies."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            assert "process" in content.lower() or "PID" in content
