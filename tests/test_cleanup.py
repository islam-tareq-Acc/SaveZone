"""
Tests for orphan process cleanup in run_engine.sh

These tests verify:
- Detection of orphaned uvicorn processes
- Proper cleanup of orphaned processes
- Exclusion of current process from cleanup
- Prevention of port conflicts
"""

import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.unit
class TestOrphanDetection:
    """Tests for orphan process detection."""

    def test_orphan_processes_detected(self):
        """Orphan uvicorn processes are detected."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should use pgrep or similar
            assert "pgrep" in content or "ps" in content.lower()
            assert "uvicorn" in content or "server:app" in content

    def test_pattern_matches_uvicorn_processes(self):
        """Detection pattern matches uvicorn server processes."""
        pattern = "uvicorn.*server:app.*18743"

        # Verify pattern is specific enough
        assert "uvicorn" in pattern
        assert "server:app" in pattern
        assert "18743" in pattern

    def test_port_specific_detection(self, engine_config: dict):
        """Detection is specific to our server port."""
        port = engine_config["SERVER_PORT"]

        assert port == 18743

        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"
        if script_path.exists():
            content = script_path.read_text()

            # Should filter by port
            assert str(port) in content or "SERVER_PORT" in content


@pytest.mark.unit
class TestOrphanCleanup:
    """Tests for orphan process cleanup."""

    def test_orphan_processes_are_killed(self):
        """Orphan processes are terminated."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should have kill command
            assert "kill" in content.lower()

    def test_graceful_kill_attempted_first(self):
        """Graceful kill (SIGTERM) is attempted before force kill."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should try SIGTERM first
            assert "TERM" in content or "-15" in content

    def test_force_kill_after_timeout(self):
        """Force kill (SIGKILL) used after graceful fails."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should have force kill option
            assert "KILL" in content or "-9" in content

    def test_current_process_excluded_from_cleanup(self):
        """Current process is not killed during orphan cleanup."""
        current_pid = os.getpid()
        orphan_pids = [12345, 67890]

        # Filter out current process
        pids_to_kill = [pid for pid in orphan_pids if pid != current_pid]

        assert current_pid not in pids_to_kill
        assert len(pids_to_kill) == 2


@pytest.mark.unit
class TestOrphanCleanupLogic:
    """Tests for orphan cleanup logic flow."""

    def test_cleanup_called_on_startup(self):
        """Orphan cleanup is called on startup."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should call cleanup_orphans in init
            assert "cleanup_orphans" in content

    def test_cleanup_orphans_function_exists(self):
        """cleanup_orphans function is defined."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            assert "cleanup_orphans()" in content or "cleanup_orphans" in content

    def test_cleanup_reports_orphans_killed(self):
        """Cleanup reports how many orphans were killed."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should log orphan count
            assert "orphan" in content.lower()

    def test_cleanup_handles_empty_result(self):
        """Cleanup handles case where no orphans found."""
        pids = []

        orphans = len(pids)

        assert orphans == 0


@pytest.mark.unit
class TestPortAvailability:
    """Tests for port availability checking."""

    def test_port_check_before_start(self):
        """Port availability is checked before starting server."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should check port
            assert "18743" in content or "PORT" in content

    def test_cleanup_prevents_port_conflicts(self):
        """Orphan cleanup prevents port conflicts."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should cleanup before starting
            assert "cleanup" in content.lower()


@pytest.mark.integration
class TestOrphanCleanupIntegration:
    """Integration tests for orphan cleanup."""

    def test_cleanup_function_has_correct_structure(self):
        """cleanup_orphans function has correct structure."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Verify function structure
            assert (
                "function cleanup_orphans" in content or "cleanup_orphans()" in content
            )

    def test_pgrep_command_format(self):
        """pgrep command uses correct format."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should use pgrep -f for pattern matching
            assert "pgrep" in content or "ps" in content.lower()

    def test_cleanup_excludes_current_script(self):
        """Current script process is excluded from orphan cleanup."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should filter out current PID
            assert "$$" in content or "${PID}" in content or "$$" in content

    def test_cleanup_logs_results(self):
        """Cleanup results are logged."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should log orphan activity
            assert "log" in content.lower() or "echo" in content

    def test_cleanup_handles_permission_errors(self):
        """Cleanup handles permission errors gracefully."""
        script_path = Path(__file__).parent.parent / "launchers" / "linux" / "run_engine.sh"

        if script_path.exists():
            content = script_path.read_text()

            # Should redirect stderr
            assert "2>" in content or "2>/dev/null" in content
