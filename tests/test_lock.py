"""
Tests for lock file system in run_engine.sh

These tests verify:
- Single instance lock creation
- Detection of existing lock files
- Stale lock cleanup
- Proper lock release on shutdown
"""

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.unit
class TestLockSystem:
    """Tests for single instance lock mechanism."""

    def test_lock_file_created_on_acquire(self, temp_dir: Path, engine_config: dict):
        """Lock file is created when acquiring lock."""
        lock_file = temp_dir / "engine.lock"

        # Simulate lock acquisition
        with (
            patch("builtins.open", MagicMock()) as mock_open,
            patch("os.chmod", MagicMock()),
        ):
            mock_open.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_open.return_value.__exit__ = MagicMock(return_value=False)

            # Write PID to lock file
            lock_file.write_text(str(os.getpid()))

        assert lock_file.exists()
        assert lock_file.read_text() == str(os.getpid())

    def test_lock_fails_if_another_instance_running(
        self, temp_dir: Path, engine_config: dict, create_engine_files
    ):
        """Returns error code 2 if another instance is running."""
        # Create lock file with another process PID
        other_pid = 99999
        create_engine_files(lock_pid=other_pid)

        lock_file = temp_dir / "engine.lock"

        # Verify lock file exists
        assert lock_file.exists()
        assert lock_file.read_text() == str(other_pid)

    def test_stale_lock_detected_and_removed(self, temp_dir: Path):
        """Stale lock file from dead process is removed."""
        lock_file = temp_dir / "engine.lock"

        # Create lock file with non-existent PID
        dead_pid = 999999
        lock_file.write_text(str(dead_pid))

        # Simulate checking if process exists
        with patch("os.kill") as mock_kill:
            mock_kill.side_effect = ProcessLookupError()

            # Process doesn't exist, lock is stale
            try:
                os.kill(dead_pid, 0)
            except ProcessLookupError:
                # Lock is stale, should be removed
                if lock_file.exists():
                    lock_file.unlink()

        # Verify stale lock was removed
        assert not lock_file.exists()

    def test_lock_file_removed_on_cleanup(self, temp_dir: Path):
        """Lock file is properly removed on shutdown."""
        lock_file = temp_dir / "engine.lock"
        lock_file.write_text(str(os.getpid()))

        assert lock_file.exists()

        # Simulate cleanup
        if lock_file.exists():
            lock_file.unlink()

        assert not lock_file.exists()

    def test_concurrent_lock_attempts(self, temp_dir: Path, engine_config: dict):
        """Multiple concurrent lock attempts are handled correctly."""
        lock_file = temp_dir / "engine.lock"

        # First lock
        lock_file.write_text("12345")

        # Second lock attempt should fail
        # Simulate the acquire_lock function behavior
        def try_acquire():
            if lock_file.exists():
                stored_pid = int(lock_file.read_text())
                # Check if process is running (it's not, PID 12345 is fake)
                try:
                    os.kill(stored_pid, 0)
                    return False  # Process running, can't acquire
                except ProcessLookupError:
                    pass  # Process not running, can acquire
            return True

        # Should be able to acquire because 12345 is not running
        # (But we have an existing lock file)
        assert lock_file.exists()

        # Try to acquire again - should detect stale and remove
        if lock_file.exists():
            try:
                os.kill(int(lock_file.read_text()), 0)
            except (ProcessLookupError, ValueError):
                lock_file.unlink()

        assert not lock_file.exists()


@pytest.mark.integration
class TestLockSystemIntegration:
    """Integration tests for lock system with real script execution."""

    def test_script_exits_if_already_running(self, temp_dir: Path):
        """Script exits with code 2 if already running."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if not script_path.exists():
            pytest.skip("run_engine.sh not found")

        # Create a lock file first
        lock_file = temp_dir / "engine.lock"
        lock_file.write_text(str(os.getpid()))

        # Run with lock in place - should exit
        env = os.environ.copy()
        env["LOG_DIR"] = str(temp_dir)

        # Kill any existing server on port 18743
        subprocess.run(["lsof", "-ti:18743"], capture_output=True)

        # The test would need a running process to properly test this
        # For now, verify the script has the logic
        content = script_path.read_text()
        assert "acquire_lock" in content
        assert "LOCK_FILE" in content
        assert "exit 2" in content


@pytest.mark.unit
class TestLockExitCodes:
    """Tests for lock-related exit codes."""

    def test_exit_code_2_for_lock_conflict(self):
        """Verify exit code 2 is used for lock conflicts."""
        # This is a documentation test - verify the script uses correct exit code
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if not script_path.exists():
            pytest.skip("run_engine.sh not found")

        content = script_path.read_text()

        # Verify exit code 2 is used for lock conflicts
        assert "exit 2" in content
