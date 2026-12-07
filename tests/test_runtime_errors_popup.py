"""Runs tests/test_runtime_errors_popup.js (dead engine, bad answers, storage
failures, broken initialisation) under pytest so CI covers it too."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_runtime_errors_popup_js():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    result = subprocess.run([node, str(ROOT / "tests" / "test_runtime_errors_popup.js")],
                            capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout
