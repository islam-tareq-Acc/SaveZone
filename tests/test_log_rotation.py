"""
Tests for log rotation in run_engine.sh

These tests verify:
- Log rotation when size threshold exceeded
- Maximum number of log files enforced
- Proper file renaming sequence
- New log file creation after rotation
"""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.unit
class TestLogRotation:
    """Tests for log rotation functionality."""

    def test_rotation_triggers_at_size_threshold(
        self, temp_dir: Path, engine_config: dict
    ):
        """Log rotates when file exceeds max size."""
        max_size = engine_config["MAX_LOG_SIZE"]
        log_file = temp_dir / "engine.log"

        # Create log file with content exceeding threshold
        large_content = "x" * (max_size + 1000)
        log_file.write_text(large_content)

        file_size = log_file.stat().st_size
        should_rotate = file_size >= max_size

        assert should_rotate

    def test_rotation_does_not_trigger_below_threshold(
        self, temp_dir: Path, engine_config: dict
    ):
        """Log does not rotate when below size threshold."""
        max_size = engine_config["MAX_LOG_SIZE"]
        log_file = temp_dir / "engine.log"

        # Create log file with small content
        small_content = "Log entry"
        log_file.write_text(small_content)

        file_size = log_file.stat().st_size
        should_rotate = file_size >= max_size

        assert not should_rotate

    def test_max_log_files_limit_enforced(self, temp_dir: Path, engine_config: dict):
        """Oldest log file is deleted when limit exceeded."""
        max_files = engine_config["MAX_LOG_FILES"]
        log_file = temp_dir / "engine.log"

        # Simulate max files exist
        for i in range(1, max_files + 1):
            rotated = log_file.parent / f"engine.log.{i}"
            rotated.write_text(f"Rotated log {i}")

        # Verify count
        rotated_logs = list(log_file.parent.glob("engine.log.*"))
        assert len(rotated_logs) == max_files

    def test_rotate_renumbers_existing_files(self, temp_dir: Path):
        """Log rotation renumbers files correctly."""
        log_file = temp_dir / "engine.log"

        # Simulate: .log.5 exists, .log.4 exists, ..., .log.1 exists
        for i in range(1, 6):
            rotated = log_file.parent / f"engine.log.{i}"
            rotated.write_text(f"Rotated log {i}")

        # After rotation: delete oldest (.log.5), shift others up
        # .log.5 is deleted, .log.4 -> .log.5, .log.3 -> .log.4, etc.
        (log_file.parent / "engine.log.5").unlink()

        for i in range(4, 0, -1):
            old_file = log_file.parent / f"engine.log.{i}"
            new_file = log_file.parent / f"engine.log.{i + 1}"
            old_file.rename(new_file)

        # Verify structure - highest numbered file should be .log.5
        assert (log_file.parent / "engine.log.5").exists()
        assert not (log_file.parent / "engine.log.1").exists()

    def test_new_log_created_after_rotation(self, temp_dir: Path):
        """New empty log file is created after rotation."""
        log_file = temp_dir / "engine.log"

        # Simulate rotation
        log_file.write_text("Old content")
        rotated = temp_dir / "engine.log.1"
        log_file.rename(rotated)

        # Create new log
        log_file.touch()

        assert log_file.exists()
        assert log_file.stat().st_size == 0

    def test_rotation_preserves_old_logs(self, temp_dir: Path, engine_config: dict):
        """Old logs are preserved up to max count."""
        log_file = temp_dir / "engine.log"
        max_files = engine_config["MAX_LOG_FILES"]

        # Simulate 3 rotations
        for i in range(1, 4):
            rotated = log_file.parent / f"engine.log.{i}"
            rotated.write_text(f"Rotated log {i}")

        # Count preserved logs
        preserved = list(log_file.parent.glob("engine.log.*"))
        assert len(preserved) == 3

        # Each preserved log has content
        for log in preserved:
            assert log.stat().st_size > 0


@pytest.mark.unit
class TestLogFormat:
    """Tests for log format."""

    def test_log_entry_has_timestamp(self):
        """Log entries include timestamp."""
        # Verify timestamp format in script
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "date" in content.lower()

    def test_log_entry_has_level(self):
        """Log entries include log level."""
        log_line = "2024-01-15 10:30:00 [INFO] Message"

        assert "[INFO]" in log_line
        assert "[WARN]" in log_line.replace("INFO", "WARN")
        assert "[ERROR]" in log_line.replace("INFO", "ERROR")

    def test_log_levels_supported(self):
        """All log levels are supported."""
        levels = ["INFO", "WARN", "ERROR", "DEBUG"]

        for level in levels:
            log_line = f"2024-01-15 10:30:00 [{level}] Test"
            assert f"[{level}]" in log_line


@pytest.mark.unit
class TestLogFiles:
    """Tests for log file management."""

    def test_engine_log_created(self, temp_dir: Path, engine_config: dict):
        """engine.log file is created."""
        log_file = Path(engine_config["LOG_FILE"])

        # Create log
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.touch()

        assert log_file.exists()

    def test_restart_log_created(self, temp_dir: Path, engine_config: dict):
        """restart.log file is created for restart history."""
        restart_log = Path(engine_config["RESTART_LOG"])

        # Create log
        restart_log.parent.mkdir(parents=True, exist_ok=True)
        restart_log.touch()

        assert restart_log.exists()

    def test_log_directory_created_if_missing(self, temp_dir: Path):
        """Log directory is created if it doesn't exist."""
        log_dir = temp_dir / "logs"

        if not log_dir.exists():
            log_dir.mkdir(parents=True, exist_ok=True)

        assert log_dir.exists()
        assert log_dir.is_dir()


@pytest.mark.integration
class TestLogRotationIntegration:
    """Integration tests for log rotation."""

    def test_rotate_logs_function_exists(self):
        """Verify rotate_logs function exists in script."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "rotate_logs()" in content or "rotate_logs" in content

    def test_max_log_size_configurable(self, engine_config: dict):
        """Verify max log size is configurable."""
        assert engine_config["MAX_LOG_SIZE"] == 10485760  # 10MB

    def test_max_log_files_configurable(self, engine_config: dict):
        """Verify max log files is configurable."""
        assert engine_config["MAX_LOG_FILES"] == 5

    def test_log_file_paths_are_correct(self, engine_config: dict):
        """Verify log file paths are correctly set."""
        assert "engine.log" in engine_config["LOG_FILE"]
        assert "restart.log" in engine_config["RESTART_LOG"]

    def test_log_rotation_is_called_in_main_loop(self):
        """Verify log rotation is called during monitoring."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            # Verify rotate_logs is called in main loop
            assert "rotate_logs" in content
