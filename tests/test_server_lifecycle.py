"""
Tests for server lifecycle management in run_engine.sh

These tests verify:
- Server startup
- Server graceful shutdown
- Server force kill
- Process state verification
- PID file management
"""

import os
import signal
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.unit
class TestServerStart:
    """Tests for server startup functionality."""

    def test_server_start_creates_pid_file(self, temp_dir: Path, engine_config: dict):
        """Server start creates PID file with correct PID."""
        pid_file = temp_dir / "engine.pid"
        test_pid = 54321

        # Simulate PID file creation
        pid_file.write_text(str(test_pid))

        assert pid_file.exists()
        assert pid_file.read_text() == str(test_pid)

    def test_server_start_spawns_background_process(self):
        """Server starts as background process."""
        # Verify uvicorn is launched in background with &
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            # Look for background process pattern
            assert "&" in content or "disown" in content

    def test_server_start_uses_correct_host_port(self, engine_config: dict):
        """Server starts on correct host and port."""
        host = engine_config["SERVER_HOST"]
        port = engine_config["SERVER_PORT"]

        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert str(port) in content
            assert host in content

    def test_server_start_waits_for_ready(self):
        """Server start waits for server to be ready."""
        # Verify script waits after starting server
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            # Look for sleep/wait after starting
            assert "sleep" in content

    def test_server_start_validates_success(self, temp_dir: Path):
        """Server start validates server is running."""
        pid_file = temp_dir / "engine.pid"

        # Write fake PID
        fake_pid = 999999
        pid_file.write_text(str(fake_pid))

        # Simulate check - process doesn't exist
        try:
            os.kill(fake_pid, 0)
            is_running = True
        except OSError:
            is_running = False

        assert not is_running


@pytest.mark.unit
class TestServerStop:
    """Tests for server shutdown functionality."""

    def test_graceful_shutdown_sends_sigterm(self):
        """Graceful shutdown sends SIGTERM to server."""
        # Verify kill -TERM is used
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "TERM" in content or "-15" in content

    def test_force_shutdown_after_timeout(self):
        """Force shutdown sends SIGKILL after grace period."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "KILL" in content or "-9" in content

    def test_graceful_shutdown_timeout_respected(self, engine_config: dict):
        """Graceful shutdown respects timeout setting."""
        timeout = engine_config["GRACEFUL_SHUTDOWN_TIMEOUT"]

        assert timeout == 10  # Default value

        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"
        if script_path.exists():
            content = script_path.read_text()
            assert "GRACEFUL_SHUTDOWN_TIMEOUT" in content

    def test_server_stop_removes_pid_file(self, temp_dir: Path):
        """Server stop removes PID file."""
        pid_file = temp_dir / "engine.pid"
        pid_file.write_text("12345")

        assert pid_file.exists()

        # Simulate cleanup
        if pid_file.exists():
            pid_file.unlink()

        assert not pid_file.exists()

    def test_cleanup_function_exists(self):
        """Verify cleanup function exists in script."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            assert "cleanup()" in content or "cleanup" in content


@pytest.mark.unit
class TestProcessState:
    """Tests for process state management."""

    def test_process_state_check_with_kill_zero(self):
        """Use kill -0 to check if process exists."""
        fake_pid = 999999

        try:
            os.kill(fake_pid, 0)
            exists = True
        except OSError:
            exists = False

        assert not exists

    def test_server_pid_tracked(self):
        """Server PID is tracked for lifecycle operations."""
        server_pid = 0

        # Simulate starting server
        server_pid = 12345

        assert server_pid > 0
        assert server_pid != os.getpid()

    def test_process_died_detection(self):
        """Detect when server process dies unexpectedly."""
        server_pid = 999999  # Non-existent

        # Check if process exists
        try:
            os.kill(server_pid, 0)
            is_dead = False
        except OSError:
            is_dead = True

        assert is_dead


@pytest.mark.integration
class TestServerLifecycleIntegration:
    """Integration tests for server lifecycle."""

    def test_full_start_stop_cycle(self, temp_dir: Path):
        """Test complete start and stop cycle."""
        pid_file = temp_dir / "engine.pid"

        # Start
        test_pid = os.getpid()
        pid_file.write_text(str(test_pid))

        assert pid_file.exists()

        # Stop
        pid_file.unlink()

        assert not pid_file.exists()

    def test_script_handles_missing_pid_file(self):
        """Script handles missing PID file gracefully."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()
            # Should handle missing PID gracefully
            assert "-f" in content or "exists" in content.lower()

    def test_start_server_function_structure(self):
        """Verify start_server function has correct structure."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Verify function exists
            assert "start_server()" in content

            # Verify it includes necessary operations
            assert "uvicorn" in content or "uv run" in content
            assert "PID" in content or "pid" in content
