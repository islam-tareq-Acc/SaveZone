"""The Start engine button works on Linux and macOS too, not only Windows.

The extension talks to a native messaging host. Until now only windows.ps1
registered that host; on POSIX the popup's Start button had nothing to call.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

import native_host

ROOT = Path(__file__).resolve().parent.parent
LINUX = ROOT / "launchers" / "linux"
SCRIPT = LINUX / "start_audio_engine.sh"
HOST_ID = "com.savezone.launcher"
EXTENSION_ID = "mbjggcpmibennbgaghcfianjiohopfkd"


def test_the_posix_host_launcher_exists_and_is_executable():
    launcher = LINUX / "native_host.sh"
    assert launcher.is_file()
    assert os.access(launcher, os.X_OK), "Chrome can only execute a file with the x bit"
    body = launcher.read_text(encoding="utf-8")
    assert "native_host.py" in body
    assert "python3" in body, "falls back to the system python when there is no venv"


def _run(action, env):
    return subprocess.run(["bash", str(SCRIPT), action], env=env,
                          capture_output=True, text=True, cwd=str(ROOT))


def test_install_host_writes_manifests_for_browsers_that_exist(tmp_path):
    home = tmp_path / "home"
    (home / ".config" / "google-chrome").mkdir(parents=True)
    (home / ".config" / "BraveSoftware" / "Brave-Browser").mkdir(parents=True)
    env = dict(os.environ, HOME=str(home), PYTHONDONTWRITEBYTECODE="1")

    result = _run("--install-host", env)
    assert result.returncode == 0, result.stderr or result.stdout

    chrome = home / ".config" / "google-chrome" / "NativeMessagingHosts" / f"{HOST_ID}.json"
    brave = (home / ".config" / "BraveSoftware" / "Brave-Browser" / "NativeMessagingHosts"
             / f"{HOST_ID}.json")
    assert chrome.is_file() and brave.is_file()
    manifest = json.loads(chrome.read_text(encoding="utf-8"))
    assert manifest["name"] == HOST_ID
    assert manifest["path"] == str(LINUX / "native_host.sh")
    assert manifest["type"] == "stdio"
    assert manifest["allowed_origins"] == [f"chrome-extension://{EXTENSION_ID}/"]
    assert not (home / ".config" / "chromium").exists(), "a browser that is not installed gets nothing"

    result = _run("--uninstall-host", env)
    assert result.returncode == 0
    assert not chrome.exists() and not brave.exists()


def test_install_host_uses_the_macos_directories_under_darwin(tmp_path):
    home = tmp_path / "home"
    (home / "Library" / "Application Support" / "Google" / "Chrome").mkdir(parents=True)
    shim = tmp_path / "bin"
    shim.mkdir()
    uname = shim / "uname"
    uname.write_text("#!/bin/sh\necho Darwin\n", encoding="utf-8")
    uname.chmod(0o755)
    env = dict(os.environ, HOME=str(home), PYTHONDONTWRITEBYTECODE="1",
               PATH=str(shim) + os.pathsep + os.environ.get("PATH", ""))

    result = _run("--install-host", env)
    assert result.returncode == 0, result.stderr or result.stdout
    manifest = (home / "Library" / "Application Support" / "Google" / "Chrome"
                / "NativeMessagingHosts" / f"{HOST_ID}.json")
    assert manifest.is_file()
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["name"] == HOST_ID
    assert data["path"] == str(LINUX / "native_host.sh")


@pytest.mark.skipif(os.name == "nt", reason="the POSIX start path")
def test_the_host_starts_the_engine_with_the_shell_wrapper(monkeypatch):
    state = {"started": False}
    calls = []

    def fake_popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        state["started"] = True
        return type("Proc", (), {"pid": 1})()

    monkeypatch.setattr(native_host, "running", lambda: state["started"])
    monkeypatch.setattr(native_host.subprocess, "Popen", fake_popen)

    result = native_host.start_engine()

    assert result == {"ok": True, "running": True, "started": True}
    assert calls and calls[0][0][:2] == ["/bin/bash", str(LINUX / "run_engine.sh")]
    assert calls[0][1].get("start_new_session") is True
