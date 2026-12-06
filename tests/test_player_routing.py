"""Popup transport commands must reach the playing tab, not only the active one.

The routing itself is exercised in tests/test_player_routing.js (a vm sandbox
with a chrome stub); this wrapper runs it under pytest so CI covers it.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_player_commands_reach_the_playing_tab():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = ROOT / "tests" / "test_player_routing.js"
    result = subprocess.run(
        [node, str(script)], capture_output=True, text=True, timeout=120, cwd=ROOT
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout
