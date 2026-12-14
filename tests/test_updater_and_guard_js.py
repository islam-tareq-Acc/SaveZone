"""Runs the two JavaScript checks under pytest, the way the other JS suites run.

The behaviour lives in tests/test_updater_words.js (the panel's updater line,
driven through the real formatter functions) and tests/test_session_null_guard.js
(the stream request that outlived its session, plus a file-wide audit for the
same mistake).
"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def run_js(script_name: str, expect: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = ROOT / "tests" / script_name
    result = subprocess.run(
        [node, str(script)], capture_output=True, text=True, timeout=120, cwd=ROOT
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert expect in result.stdout, result.stdout
    return result.stdout


def test_the_panel_says_why_an_update_was_rolled_back():
    run_js("test_updater_words.js", "all checks passed")


def test_a_released_session_cannot_break_a_stream_request():
    run_js("test_session_null_guard.js", "checks passed")
