"""
Shared pytest fixtures for SaveZone Engine Wrapper tests.
"""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Generator
from unittest.mock import MagicMock, patch

import pytest

import sys
from pathlib import Path

# Sources moved into folders; tests import them by bare module name.
_ROOT = Path(__file__).resolve().parent.parent
for _folder in (_ROOT / "tools", _ROOT / "src" / "engine"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))


@pytest.fixture(autouse=True)
def _reset_restart_state():
    """The engine's restart flags live on the module, so they outlive a test.

    A test that commits a restart would otherwise leave the link gate closed for
    every test after it, and the failure would look like a broken endpoint
    rather than leftover state.
    """
    import server

    def clear():
        server._restart_requested.clear()
        server._restart_going.clear()
        server._restart_reason.clear()
        server._restart_watcher_started = False
        server._set_install_in_progress(False)

    clear()
    yield
    clear()


@pytest.fixture
def temp_dir(tmp_path: Path) -> Generator[Path, None, None]:
    """Provide a clean temporary directory for tests."""
    yield tmp_path
    # Cleanup is automatic with tmp_path


@pytest.fixture
def engine_config(temp_dir: Path) -> dict:
    """Default engine configuration for tests."""
    return {
        "HEALTH_CHECK_INTERVAL": 30,
        "HEALTH_CHECK_TIMEOUT": 5,
        "MAX_RESTARTS_PER_HOUR": 5,
        "INITIAL_RESTART_DELAY": 5,
        "MAX_RESTART_DELAY": 60,
        "SERVER_PORT": 18743,
        "SERVER_HOST": "127.0.0.1",
        "GRACEFUL_SHUTDOWN_TIMEOUT": 10,
        "MAX_LOG_SIZE": 10485760,  # 10MB
        "MAX_LOG_FILES": 5,
        "LOG_DIR": str(temp_dir),
        "LOG_FILE": str(temp_dir / "engine.log"),
        "RESTART_LOG": str(temp_dir / "restart.log"),
        "PID_FILE": str(temp_dir / "engine.pid"),
        "LOCK_FILE": str(temp_dir / "engine.lock"),
        "ALERT_FILE": str(temp_dir / "engine.alert"),
        "PROJECT_DIR": str(temp_dir),
    }


@pytest.fixture
def mock_successful_ping():
    """Mock a successful /ping response."""
    response = MagicMock()
    response.ok = True
    response.status_code = 200
    response.json.return_value = {"status": "ok", "mode": "service"}
    return response


@pytest.fixture
def mock_failed_ping():
    """Mock a failed /ping response."""
    response = MagicMock()
    response.ok = False
    response.status_code = 500
    return response


@pytest.fixture
def mock_timeout_ping():
    """Mock a timed out /ping response."""
    response = MagicMock()
    response.ok = False
    response.status_code = 0
    return response


@pytest.fixture
def mock_process_running():
    """Mock a running server process."""
    process = MagicMock()
    process.pid = 12345
    process.poll.return_value = None  # Still running
    return process


@pytest.fixture
def mock_process_dead():
    """Mock a dead server process."""
    process = MagicMock()
    process.pid = 12345
    process.poll.return_value = 1  # Exited
    return process


@pytest.fixture
def sample_log_content() -> str:
    """Sample log content for testing."""
    return """
2024-01-15 10:30:00 [INFO]  Engine started (PID: 12345)
2024-01-15 10:30:03 [INFO]  Health check passed
2024-01-15 10:35:00 [WARN]  Health check failed (attempt 1/3)
2024-01-15 10:35:30 [WARN]  Health check failed (attempt 2/3)
2024-01-15 10:36:00 [ERROR] Health check failed (attempt 3/3) - Restarting
2024-01-15 10:36:05 [INFO]  Server stopped (graceful)
2024-01-15 10:36:10 [INFO]  Server started (PID: 12346)
2024-01-15 10:36:13 [INFO]  Health check passed
""".strip()


@pytest.fixture
def sample_alert_content() -> dict:
    """Sample alert content for testing."""
    return {
        "timestamp": "2024-01-15T10:30:00+00:00",
        "reason": "restart_limit_exceeded",
        "restart_count": 5,
        "hour_started": "2024-01-15T09:30:00+00:00",
        "message": "Engine is experiencing issues. Check engine.log for details.",
    }


@pytest.fixture
def create_engine_files(temp_dir: Path, engine_config: dict):
    """Factory to create engine files in temp directory."""

    def _create(
        log_content: str = "",
        alert_content: dict = None,
        pid: int = None,
        lock_pid: int = None,
    ):
        # Create log file
        if log_content:
            (temp_dir / "engine.log").write_text(log_content)

        # Create alert file
        if alert_content:
            (temp_dir / "engine.alert").write_text(json.dumps(alert_content, indent=2))

        # Create PID file
        if pid:
            (temp_dir / "engine.pid").write_text(str(pid))

        # Create lock file
        if lock_pid:
            (temp_dir / "engine.lock").write_text(str(lock_pid))

        return temp_dir

    return _create


@pytest.fixture
def mock_subprocess():
    """Mock subprocess module for testing script execution."""
    with (
        patch("subprocess.run") as mock_run,
        patch("subprocess.Popen") as mock_popen,
        patch("subprocess.kill") as mock_kill,
        patch("subprocess.getpgid") as mock_getpgid,
    ):
        # Default successful run
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=b'{"status":"ok"}',
            stderr=b"",
        )

        # Default Popen
        process = MagicMock()
        process.pid = 12345
        process.poll.return_value = None
        process.terminate = MagicMock()
        process.kill = MagicMock()
        mock_popen.return_value = process

        yield {
            "run": mock_run,
            "Popen": mock_popen,
            "kill": mock_kill,
            "getpgid": mock_getpgid,
            "process": process,
        }


@pytest.fixture
def mock_os_calls():
    """Mock OS-level calls."""
    with (
        patch("os.path.exists") as mock_exists,
        patch("os.remove") as mock_remove,
        patch("os.kill") as mock_kill,
        patch("os.getpid") as mock_getpid,
        patch("shutil.rmtree") as mock_rmtree,
        patch("shutil.copy") as mock_copy,
        patch("shutil.move") as mock_move,
        patch("stat") as mock_stat,
    ):
        # Default: path exists
        mock_exists.return_value = True

        # Default: PID exists
        def exists_side_effect(path):
            if "non_existent" in str(path):
                return False
            return True

        mock_exists.side_effect = exists_side_effect

        # Default: stat returns file size
        mock_stat_result = MagicMock()
        mock_stat_result.st_size = 1024
        mock_stat.return_value = mock_stat_result

        yield {
            "exists": mock_exists,
            "remove": mock_remove,
            "kill": mock_kill,
            "getpid": mock_getpid,
            "rmtree": mock_rmtree,
            "copy": mock_copy,
            "move": mock_move,
            "stat": mock_stat,
        }
