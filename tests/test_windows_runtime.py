"""Real runtime/API regression tests, with no YouTube or network dependencies.

Unlike the historical wrapper tests, these start the shipped supervisor and
actual uvicorn child. They run on Windows and Linux (including Unicode paths).
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest

from tests.paths import ENGINE, WINDOWS
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
import windows_supervisor as supervisor


def wait_until(predicate, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.1)
    raise AssertionError("Runtime condition did not become true before the deadline")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def running_engine(tmp_path):
    state = tmp_path / "runtime with spaces العربية"
    port = free_port()
    env = os.environ.copy()
    env["XDG_CONFIG_HOME"] = str(tmp_path / "config")
    process = subprocess.Popen(
        [sys.executable, "-B", str(ENGINE / "windows_supervisor.py"), "run", "--state-dir", str(state), "--port", str(port)],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        wait_until(lambda: supervisor.health(port) or (process.poll() is not None and pytest.fail(process.stdout.read())))
        yield process, state, port
    finally:
        runtime = supervisor.read_json(state / "runtime.json")
        if runtime.get("instance"):
            supervisor.write_json(state / "stop.json", {"instance": runtime["instance"]})
        try:
            process.wait(timeout=25)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
            pytest.fail("Supervisor failed to stop; inspect test logs")
        process.stdout.close()


def test_real_lifecycle_duplicate_and_safe_stop(tmp_path):
    with running_engine(tmp_path) as (process, state, port):
        initial = supervisor.read_json(state / "runtime.json")
        assert initial["engine_pid"] != process.pid
        duplicate = subprocess.run(
            [sys.executable, str(ENGINE / "windows_supervisor.py"), "run", "--state-dir", str(state), "--port", str(port)],
            capture_output=True, text=True, timeout=5)
        assert duplicate.returncode == 2
        assert supervisor.health(port, initial["instance"])
        assert supervisor.request_stop(state) == 0
        process.wait(timeout=10)
        assert process.returncode == 0
        assert not supervisor.health(port)
        assert not (state / "runtime.json").exists()


def test_real_restart_after_child_crash(tmp_path):
    with running_engine(tmp_path) as (process, state, port):
        initial = supervisor.read_json(state / "runtime.json")
        wait_until(lambda: "Engine ready" in (state / "supervisor.log").read_text(encoding="utf-8"))
        os.kill(initial["engine_pid"], signal.SIGTERM)

        def restarted():
            current = supervisor.read_json(state / "runtime.json")
            return current.get("engine_pid") != initial["engine_pid"] and supervisor.health(port, initial["instance"])

        wait_until(restarted)
        assert process.poll() is None
        assert "Restart 1" in (state / "supervisor.log").read_text(encoding="utf-8")


def test_occupied_port_does_not_kill_listener(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        result = supervisor.run(tmp_path, port)
        assert result == 3
        assert listener.getsockname()[1] == port
        assert not (tmp_path / "runtime.json").exists()


def test_stale_stop_state_never_kills_a_pid(tmp_path):
    supervisor.write_json(tmp_path / "runtime.json", {"instance": "stale", "engine_pid": os.getpid()})
    assert supervisor.request_stop(tmp_path) == 0
    assert not (tmp_path / "stop.json").exists()


def test_file_lock_released_and_reacquired(tmp_path):
    first = supervisor.InstanceLock(tmp_path / "engine.lock")
    second = supervisor.InstanceLock(tmp_path / "engine.lock")
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_log_rotation(tmp_path):
    log = tmp_path / "engine.log"
    log.write_text("old log", encoding="utf-8")
    supervisor.rotate_engine_log(log, max_bytes=3)
    assert not log.exists()
    assert (tmp_path / "engine.log.1").read_text(encoding="utf-8") == "old log"


def test_health_identifies_engine_and_rejects_wrong_instance(tmp_path):
    with running_engine(tmp_path) as (_, state, port):
        payload = supervisor.health(port)
        assert payload["engine"] == "savezone"
        assert payload["instance"]
        assert not supervisor.health(port, "wrong-instance")


def test_live_api_auth_settings_and_preflight(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path)
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    headers = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
    with TestClient(server.app) as client:
        assert client.get("/ping").json()["engine"] == "savezone"
        assert client.get("/settings/save_path").status_code == 401
        target = tmp_path / "Downloaded العربية"
        changed = client.post("/settings/save_path", json={"path": str(target)}, headers=headers)
        assert changed.status_code == 200
        assert target.is_dir()
        assert client.get("/settings/save_path", headers=headers).json()["save_path"] == str(target.resolve())
        assert server.load_persisted_save_path() == target.resolve()
        assert client.get("/check_file_exists", params={"filename": "../escape.mp4"}, headers=headers).status_code == 400
        assert client.get("/formats/invalid", headers=headers).status_code == 400
        preflight = client.options("/settings/save_path", headers={
            "Origin": "https://www.youtube.com", "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-SaveZone-Auth", "Access-Control-Request-Private-Network": "true"})
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "https://www.youtube.com"
        bad_origin = client.options("/settings/save_path", headers={
            "Origin": "https://example.invalid", "Access-Control-Request-Method": "GET"})
        assert "access-control-allow-origin" not in bad_origin.headers


@pytest.mark.parametrize("payload", [{}, {"save_path": ""}, {"save_path": None}, [], "invalid", {"save_path": 42}])
def test_empty_settings_not_treated_as_current_folder(tmp_path, monkeypatch, payload):
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(server, "SETTINGS_FILE", config)
    assert server.load_persisted_save_path() is None


@pytest.mark.parametrize("name", ["CON", "nul", "AUX.mp4", "COM1", "lpt9", "PRN", "CON."])
def test_windows_reserved_playlist_folders(name):
    assert server.sanitize_dir_name(name).startswith("_")


def test_unicode_playlist_folder_kept():
    assert server.sanitize_dir_name("محاضرات المحاسبة") == "محاضرات المحاسبة"


def test_ffmpeg_executable_works():
    assert Path(server.FFMPEG_PATH).is_file()
    assert subprocess.run([server.FFMPEG_PATH, "-version"], capture_output=True, timeout=10).returncode == 0


def test_version_matches_everywhere():
    """The engine and the source manifest carry one version.

    Comparing them with server.ENGINE_VERSION instead of a literal keeps a
    release bump to one place and still catches a forgotten file.
    """
    manifest = json.loads((ROOT / "src" / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == server.ENGINE_VERSION


def test_extension_build_contains_only_extension_assets(tmp_path):
    import build_extension
    dest = build_extension.build(tmp_path / "extension")
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == server.ENGINE_VERSION
    assert not list(dest.rglob("*.py"))
    assert not list(dest.rglob("__pycache__"))
    for file in ["popup.html", "advanced.html"]:
        assert 'src="download_names.js"' in (dest / file).read_text(encoding="utf-8")
    # The popup loads the update notice formatter; it has to be in the build.
    assert (dest / "update_check.js").is_file()


def test_powershell_native_commands_do_not_embed_python_quoted_programs():
    source = (WINDOWS / "windows.ps1").read_text(encoding="utf-8")
    assert "windows_check.py" in source
    assert "Start-Job" not in source
    assert "Clear-OrphanProcesses" not in source
