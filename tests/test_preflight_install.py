"""The install happens before yt-dlp exists, and every yt-dlp route is gated.

The reviewer's two P1s: an install that runs after server.py imported yt_dlp
still leaves an old core in memory against new files, and four routes were
outside the install window. Both are structural now, and these tests fail if
either slips back.
"""
import contextlib
import inspect
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import engine_updates
import preflight_install
import server

from tests.paths import ENGINE, LINUX, ROOT, WINDOWS
HTTP_AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


@pytest.fixture(autouse=True)
def _settings_in_tmp(tmp_path, monkeypatch):
    """The pre-flight now takes the lock and writes a marker: never the real one."""
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    return tmp_path

# The helpers that reach yt-dlp. A route that calls one of these, or names
# yt_dlp directly, is a yt-dlp route.
YTDLP_MARKERS = (
    "yt_dlp", "extract_link_info", "extract_youtube_info", "extract_playlist_entries",
    "extract_link_playlist_entries", "resolve_stream_url", "run_single_download",
    "playlist_batch_worker", "collect_and_dedupe_formats", "_extract_info_for_stream",
)


# ── 1. the install cannot run in a process that has yt-dlp loaded ────────


def test_the_preflight_never_imports_yt_dlp():
    """Run it in a clean interpreter and look at sys.modules, not at our hopes."""
    code = (
        "import sys, preflight_install\n"
        "assert 'yt_dlp' not in sys.modules, 'preflight pulled yt_dlp in'\n"
        "print('clean')\n"
    )
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=ENGINE,
                         capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert "clean" in out.stdout


def test_the_engine_process_does_import_yt_dlp():
    """The other half of the claim: the process that serves does load it."""
    assert "yt_dlp" in sys.modules, "server.py imports yt_dlp, so the order matters"


def test_the_launchers_run_the_preflight_before_the_engine(tmp_path, monkeypatch):
    sh = (LINUX / "run_engine.sh").read_text(encoding="utf-8")
    assert "preflight_install.py" in sh
    assert sh.index("preflight_install\n") < sh.index("-m uvicorn server:app")

    ps = (ENGINE / "windows_supervisor.py").read_text(encoding="utf-8")
    assert "preflight_install.py" in ps
    assert ps.index("preflight_install.py") < ps.index("subprocess.Popen(")

    cmd = (WINDOWS / "START_SaveZone.cmd").read_text(encoding="utf-8", errors="replace")
    assert "preflight_install.py" in cmd


def test_the_preflight_installs_and_clears_the_flag(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(engine_updates, "pending_install_version", lambda: "2026.12.12")
    monkeypatch.setattr(engine_updates, "apply_pending_install",
                        lambda: calls.append("install") or {"status": "updated"})
    monkeypatch.setattr(engine_updates, "clear_pending_restart_on_start",
                        lambda: calls.append("clear") or True)

    assert preflight_install.install_pending() == 0
    assert calls == ["install", "clear"], "it installs, then stops asking for a restart"
    assert "installed" in capsys.readouterr().out


def test_a_failed_preflight_still_lets_the_engine_start(monkeypatch, capsys):
    monkeypatch.setattr(engine_updates, "pending_install_version", lambda: "2026.12.12")
    monkeypatch.setattr(engine_updates, "apply_pending_install",
                        lambda: {"status": "install_failed", "reason": "pip said no"})
    monkeypatch.setattr(engine_updates, "clear_pending_restart_on_start",
                        lambda: pytest.fail("a failed install must not clear the flag"))

    assert preflight_install.install_pending() == 0, "the launcher must go on and start the engine"
    out = capsys.readouterr().out
    assert "could not install" in out and "pip said no" in out
    assert "starting on the version that already works" in out


def test_nothing_recorded_means_nothing_happens(monkeypatch):
    monkeypatch.setattr(engine_updates, "pending_install_version", lambda: None)
    monkeypatch.setattr(engine_updates, "apply_pending_install",
                        lambda: pytest.fail("nothing to install"))
    assert preflight_install.install_pending() == 0


# ── 2. one installer at a time ───────────────────────────────────────────


def test_two_installs_do_not_fight(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    seen = {"ran": [], "held": {}, "released": 0.0}

    def fake_install(v, **k):
        seen["ran"].append(v)
        seen["installed_at"] = time.time()
        return True, ""

    monkeypatch.setattr(engine_updates, "read_state", lambda: {"pending_install": "2026.12.12"})
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: tmp_path / "backup")
    monkeypatch.setattr(engine_updates, "install", fake_install)
    monkeypatch.setattr(engine_updates, "verify", lambda v, **k: (True, ""))
    monkeypatch.setattr(engine_updates, "write_state", lambda state: None)
    monkeypatch.setattr(engine_updates, "log_event", lambda *a, **k: None)

    held = threading.Event()

    def holder():
        with engine_updates.install_lock() as mine:
            assert mine
            held.set()
            time.sleep(0.5)
            seen["held"]["ran"] = list(seen["ran"])
            seen["released"] = time.time()

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(5)

    outcome = engine_updates.apply_pending_install()
    t.join(5)

    assert outcome["status"] == "updated"
    assert seen["held"]["ran"] == [], "a second installer must not touch the venv while the lock is held"
    assert seen["installed_at"] >= seen["released"], "it installs only after the lock is released"
    assert seen["ran"] == ["2026.12.12"], "it installs once"


def test_preflight_holds_the_lock_while_the_marker_exists(tmp_path, monkeypatch):
    seen = {}

    @contextlib.contextmanager
    def fake_lock():
        (tmp_path / "install.lock").write_text(
            f"{os.getpid()}\n{time.time()}", encoding="utf-8"
        )
        seen["locked"] = True
        try:
            yield True
        finally:
            (tmp_path / "install.lock").unlink(missing_ok=True)

    monkeypatch.setattr(engine_updates, "install_lock", fake_lock)

    def fake_apply():
        marker = tmp_path / "installing"
        seen["marker"] = marker.exists()
        seen["owner"] = marker.read_text(encoding="utf-8").splitlines()[2]
        return {"status": "nothing"}

    monkeypatch.setattr(engine_updates, "apply_pending_install", fake_apply)
    monkeypatch.setattr(engine_updates, "pending_install_version", lambda: "2026.12.12")

    assert preflight_install.install_pending() == 0
    assert seen["locked"] is True
    assert seen["marker"] is True, "the marker is written only under the lock"
    assert seen["owner"] == str(os.getpid())
    assert not (tmp_path / "installing").exists()
    assert not (tmp_path / "install.lock").exists()


# ── 3. every yt-dlp route is gated, and the list is complete ─────────────


def _ytdlp_route_paths():
    found = set()
    for route in server.app.routes:
        path = getattr(route, "path", "")
        endpoint = getattr(route, "endpoint", None)
        if not path or endpoint is None:
            continue
        try:
            source = inspect.getsource(endpoint)
        except (OSError, TypeError):
            continue
        if any(marker in source for marker in YTDLP_MARKERS):
            found.add(path)
    return found


def test_the_gated_list_covers_every_route_that_touches_yt_dlp():
    found = _ytdlp_route_paths()
    open_by_design = set(server.ALWAYS_OPEN_ROUTES)
    missing = found - set(server.YTDLP_ROUTES) - open_by_design
    assert not missing, f"these routes run yt-dlp but are not gated: {sorted(missing)}"
    # The other direction: every gated path must be a real route. A route can
    # be gated without naming a helper itself - resuming a batch hands the work
    # back to a worker that is already running - so this checks existence, not
    # whether the scan found it.
    real = {getattr(route, "path", "") for route in server.app.routes}
    assert set(server.YTDLP_ROUTES) <= real, sorted(set(server.YTDLP_ROUTES) - real)


def test_the_always_open_routes_only_read_the_version():
    """A status route may look at yt_dlp.version; it may not extract anything."""
    extraction = tuple(m for m in YTDLP_MARKERS if m != "yt_dlp")
    for route in server.app.routes:
        if getattr(route, "path", "") in server.ALWAYS_OPEN_ROUTES:
            source = inspect.getsource(route.endpoint)
            assert not any(marker in source for marker in extraction), route.path


def test_every_ytdlp_route_answers_503_during_the_window(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)
    with TestClient(server.app) as client:
        server._set_install_in_progress(True)
        answers = {}
        for path in sorted(server.YTDLP_ROUTES):
            url = path.format(video_id="dQw4w9WgXcQ", dl_id="dl-1", batch_id="b-1")
            method = "post" if path in ("/playlist/start", "/link/playlist/start",
                                        "/playlist/batches/{batch_id}/resume") else "get"
            call = getattr(client, method)
            answers[path] = call(url, headers=HTTP_AUTH).status_code
        server._set_install_in_progress(False)
    assert answers and all(code == 503 for code in answers.values()), answers


def test_the_ping_and_the_status_stay_open_during_the_window(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)
    with TestClient(server.app) as client:
        server._set_install_in_progress(True)
        assert client.get("/ping", headers=HTTP_AUTH).status_code == 200
        assert client.get("/downloads/status", headers=HTTP_AUTH).status_code == 200
        server._set_install_in_progress(False)


# ── 4. the docs say what is downloaded and how to refuse it ──────────────


@pytest.mark.parametrize("name", ["README.en.md", "README.md"])
def test_the_readme_discloses_the_downloads(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert "SAVEZONE_NO_JS_RUNTIME_DOWNLOAD" in text, "how to refuse Deno"
    assert "SAVEZONE_NO_CHALLENGE_SCRIPTS" in text, "how to refuse the challenge scripts"
    assert "SAVEZONE_NO_UPDATE_CHECK" in text, "how to refuse the update"
    assert "2.9.9" in text, "which Deno build"
    assert "github.com/denoland/deno" in text, "where it comes from"
    assert "sha256" in text, "that it is checksum-pinned"


# ── 5. the 409 names this platform's launcher ────────────────────────────


def test_the_restart_refusal_names_the_right_launcher(monkeypatch):
    monkeypatch.setattr(server.os, "name", "posix")
    assert "./launchers/linux/run_engine.sh" in server.launcher_advice()
    monkeypatch.setattr(server.os, "name", "nt")
    assert "launchers/windows/START_SaveZone.cmd" in server.launcher_advice()
