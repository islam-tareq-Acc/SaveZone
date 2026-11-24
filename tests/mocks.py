"""
Mock utilities for testing SaveZone Engine Wrapper.

This module provides mock implementations of bash script functions
for unit testing in Python.
"""

import json
import os
import time
from pathlib import Path
from typing import Any, Optional
from unittest.mock import MagicMock, patch


class MockFileSystem:
    """Mock file system for testing file operations."""

    def __init__(self):
        self.files: dict[str, str] = {}
        self.file_sizes: dict[str, int] = {}
        self.file_exists: dict[str, bool] = {}

    def write(self, path: str, content: str):
        """Write content to file."""
        self.files[path] = content
        self.file_exists[path] = True
        self.file_sizes[path] = len(content.encode())

    def read(self, path: str) -> str:
        """Read content from file."""
        if path not in self.files:
            raise FileNotFoundError(f"File not found: {path}")
        return self.files[path]

    def exists(self, path: str) -> bool:
        """Check if file exists."""
        return self.file_exists.get(path, False)

    def delete(self, path: str):
        """Delete file."""
        self.files.pop(path, None)
        self.file_exists.pop(path, None)
        self.file_sizes.pop(path, None)

    def get_size(self, path: str) -> int:
        """Get file size."""
        return self.file_sizes.get(path, 0)

    def create_stale_lock(self, pid: int):
        """Create a stale lock file."""
        self.write("engine.lock", str(pid))
        self.file_exists["engine.lock"] = True


class MockProcess:
    """Mock process for testing subprocess operations."""

    def __init__(self, pid: int = 12345, running: bool = True):
        self.pid = pid
        self._running = running
        self.terminated = False
        self.killed = False

    def poll(self) -> Optional[int]:
        """Check if process is still running."""
        return None if self._running else 1

    def terminate(self):
        """Terminate process gracefully."""
        self.terminated = True
        self._running = False

    def kill(self):
        """Force kill process."""
        self.killed = True
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running


class MockCurl:
    """Mock curl command for health checks."""

    def __init__(
        self, response_code: int = 200, response_body: str = '{"status":"ok"}'
    ):
        self.response_code = response_code
        self.response_body = response_body
        self.call_count = 0
        self.last_url = None

    def __call__(self, url: str, *args, **kwargs) -> MagicMock:
        """Simulate curl call."""
        self.call_count += 1
        self.last_url = url

        response = MagicMock()
        response.ok = self.response_code == 200
        response.status_code = self.response_code

        # Parse output from curl -w format
        output_parts = {}
        if hasattr(self, "_output_format"):
            for key in ["http_code", "url_effective"]:
                if key in self._output_format:
                    output_parts[key] = getattr(self, f"_{key}", "")

        response.text = self.response_body
        response.json.return_value = (
            json.loads(self.response_body) if self.response_body else {}
        )

        return response

    def set_response(self, code: int, body: str):
        """Update response."""
        self.response_code = code
        self.response_body = body


class MockPgrep:
    """Mock pgrep command for orphan process detection."""

    def __init__(self, pids: list[int] = None):
        self.pids = pids or []
        self.call_count = 0
        self.last_pattern = None

    def __call__(self, pattern: str) -> list[int]:
        """Return mock PIDs."""
        self.call_count += 1
        self.last_pattern = pattern
        return self.pids

    def set_pids(self, pids: list[int]):
        """Update returned PIDs."""
        self.pids = pids


class EngineState:
    """Track engine state for testing."""

    def __init__(self):
        self.server_pid: int = 0
        self.failure_count: int = 0
        self.restart_count: int = 0
        self.restart_delay: int = 5
        self.consecutive_successes: int = 0
        self.should_run: bool = True
        self.alive: bool = True
        self.restart_reason: Optional[str] = None
        self.log_entries: list[tuple[str, str]] = []  # (level, message)
        self.alert_created: bool = False
        self.alert_content: Optional[dict] = None
        self.orphans_killed: list[int] = []

    def reset(self):
        """Reset to initial state."""
        self.__init__()

    def health_check(self) -> bool:
        """Simulate health check."""
        if self.alive and self.failure_count < 3:
            return True
        return False

    def simulate_failure(self):
        """Simulate a failed health check."""
        self.failure_count += 1
        self.consecutive_successes = 0
        if self.failure_count >= 3:
            self.restart_reason = "health_check_failed"

    def simulate_success(self):
        """Simulate a successful health check."""
        self.failure_count = 0
        self.consecutive_successes += 1
        if self.consecutive_successes >= 3:
            self.alert_created = False

    def simulate_restart(self):
        """Simulate server restart."""
        self.restart_count += 1
        self.server_pid += 1
        self.failure_count = 0
        self.consecutive_successes = 0
        self.restart_delay = min(self.restart_delay * 2, 60)
        self.alive = True

    def simulate_crash(self):
        """Simulate server crash."""
        self.alive = False
        self.restart_reason = "process_died"


class ScriptRunner:
    """Run bash script and capture output for testing."""

    def __init__(self, script_path: str, temp_dir: Path):
        self.script_path = script_path
        self.temp_dir = temp_dir
        self.env = os.environ.copy()
        self.env["DEBUG"] = "1"

    def run(self, *args, check: bool = True) -> subprocess.CompletedProcess:
        """Run script with arguments."""
        import subprocess

        cmd = ["bash", self.script_path] + list(args)
        result = subprocess.run(
            cmd,
            cwd=self.temp_dir,
            capture_output=True,
            text=True,
            env=self.env,
        )

        if check and result.returncode != 0:
            raise RuntimeError(
                f"Script failed with code {result.returncode}\n"
                f"stdout: {result.stdout}\n"
                f"stderr: {result.stderr}"
            )

        return result

    def run_in_background(self, *args) -> subprocess.Popen:
        """Run script in background."""
        import subprocess

        cmd = ["bash", self.script_path] + list(args)
        return subprocess.Popen(
            cmd,
            cwd=self.temp_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env,
        )


def create_mock_api_fetch(success: bool = True, response_data: dict = None):
    """Create a mock apiFetch function for JavaScript testing."""
    if response_data is None:
        response_data = {"status": "ok"}

    mock_response = MagicMock()
    mock_response.ok = success
    mock_response.status = 200 if success else 500
    mock_response.json.return_value = response_data

    return mock_response
