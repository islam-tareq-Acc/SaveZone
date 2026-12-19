"""One exit code means "I am restarting myself on purpose".

The launchers (windows_supervisor.py, run_engine.sh) restart the engine when
it dies. They must treat this code as a planned restart: no crash backoff, no
count against the crash limit, no "stopped unexpectedly" message. The engine
also drops a marker file, because the shell launcher cannot read a child's
exit code after the fact.
"""
from __future__ import annotations

import os
from pathlib import Path

RESTART_EXIT_CODE = 87
RESTART_MARKER = "engine.restart"


def marker_path(state_dir: Path | str) -> Path:
    return Path(state_dir) / RESTART_MARKER


def note_restart(state_dir: Path | str, reason: str) -> None:
    """Leave the marker before exiting, so a shell launcher sees the intent."""
    path = marker_path(state_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(reason, encoding="utf-8")
    except OSError:
        pass


def consume_restart_marker(state_dir: Path | str) -> str | None:
    """The reason a restart was asked for, and clear it. None when not ours."""
    path = marker_path(state_dir)
    try:
        reason = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        os.remove(path)
    except OSError:
        pass
    return reason or "restart requested"
