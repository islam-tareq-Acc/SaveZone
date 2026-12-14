"""The engine restarts itself, and never in the middle of a download.

The launcher half of this is proven on a real process by /tmp e2e runs; these
tests pin the rules the engine itself must follow.
"""
import asyncio
from pathlib import Path

import pytest

import engine_restart
import engine_updates
import server

AUTH = {"x_savezone_auth": server.API_AUTH_TOKEN}


@pytest.fixture(autouse=True)
def clean_restart_state(monkeypatch, tmp_path):
    server._restart_requested.clear()
    server._restart_reason.clear()
    server._restart_watcher_started = False
    monkeypatch.setattr(server, "STATE_DIR", tmp_path)
    # These describe the engine under a launcher, which is the only case where
    # it may restart itself at all (tests/test_restart_safety.py covers the
    # unsupervised case: it must stay up).
    monkeypatch.setenv("SAVEZONE_SUPERVISED", "1")
    yield
    server._restart_requested.clear()
    server._restart_reason.clear()
    server._restart_watcher_started = False


def test_the_restart_code_is_one_number(monkeypatch):
    assert engine_restart.RESTART_EXIT_CODE == 87


def test_the_endpoint_answers_and_marks_a_restart_pending(monkeypatch):
    started = []
    monkeypatch.setattr(server, "_restart_watcher", lambda: started.append(True))
    result = asyncio.run(server.engine_restart_endpoint(body={"reason": "test"}, **AUTH))
    assert result["status"] == "restarting"
    assert server.restart_pending() is True
    assert started == [True], "the watcher runs once"


def test_the_restart_waits_for_every_download_to_finish(monkeypatch, tmp_path):
    """Never cut a download in half: the exit happens after the queue is empty."""
    counts = iter([2, 1, 0])
    exits = []
    monkeypatch.setattr(server, "active_download_count", lambda: next(counts))
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)
    monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
    monkeypatch.setattr(server.logging, "shutdown", lambda: None)
    server._restart_reason.append("unit test")

    server._restart_watcher()

    assert exits == [engine_restart.RESTART_EXIT_CODE], "one exit, with the restart code"
    marker = engine_restart.marker_path(tmp_path)
    assert marker.read_text(encoding="utf-8") == "unit test"


def test_the_marker_is_consumed_once_by_the_launcher(tmp_path):
    engine_restart.note_restart(tmp_path, "downloader updated")
    assert engine_restart.consume_restart_marker(tmp_path) == "downloader updated"
    assert engine_restart.consume_restart_marker(tmp_path) is None


def test_the_updater_asks_for_a_restart_when_a_release_is_available(monkeypatch, tmp_path):
    """The engine wires the updater's callback to its own restart request."""
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: tmp_path / "cfg")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)
    monkeypatch.setattr(server, "_restart_watcher", lambda: None)

    from fastapi.testclient import TestClient
    with TestClient(server.app):
        pass

    assert engine_updates.on_release_available is not engine_updates._ignore_release
    engine_updates.on_release_available({"status": "available", "to": "2026.12.6"})
    assert server.restart_pending() is True


def test_a_running_download_keeps_the_engine_alive(monkeypatch):
    """active_download_count counts only work that is actually happening.

    A paused download is excluded: it never finishes, and waiting on it is what
    left the engine saying "restarting" for ever.
    """
    server.ACTIVE_DOWNLOADS.clear()
    server.ACTIVE_DOWNLOADS["a"] = {"state": "in_progress"}
    server.ACTIVE_DOWNLOADS["b"] = {"state": "finished"}
    server.ACTIVE_DOWNLOADS["c"] = {"state": "error"}
    server.ACTIVE_DOWNLOADS["d"] = {"state": "paused"}
    assert server.active_download_count() == 1
    server.ACTIVE_DOWNLOADS.clear()


def test_ping_says_a_restart_is_on_its_way(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(server, "_restart_watcher", lambda: None)
    with TestClient(server.app) as c:
        assert c.get("/ping").json()["restart_pending"] is False
        asyncio.run(server.engine_restart_endpoint(body=None, **AUTH))
        assert c.get("/ping").json()["restart_pending"] is True
