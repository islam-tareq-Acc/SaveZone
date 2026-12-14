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
    left = []
    monkeypatch.setattr(server, "_exit_for_restart", lambda: left.append(True))
    result = asyncio.run(server.engine_restart_endpoint(body={"reason": "test"}, **AUTH))
    assert result["status"] == "restarting"
    assert server.restart_pending() is True
    assert left == [True], "it leaves, once"


def test_a_running_download_is_drained_before_the_restart(monkeypatch, tmp_path):
    """Never cut a download in half: the button waits until the queue is empty."""
    server.ACTIVE_DOWNLOADS["dl"] = {"state": "in_progress"}
    drained = []
    monkeypatch.setattr(server, "_drain_then_restart", lambda: drained.append(True))

    result = asyncio.run(server.engine_restart_endpoint(body={"reason": "test"}, **AUTH))

    assert result["status"] == "waiting"
    assert drained == [True], "the drain runs and leaves when the download is done"
    assert server.restart_pending() is True, "it is on its way, just not yet"
    assert server.restart_going() is False, "and the door is still open"


def test_the_exit_notes_the_marker_the_launcher_reads(monkeypatch, tmp_path):
    exits = []
    monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
    monkeypatch.setattr(server.logging, "shutdown", lambda: None)
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)
    server._restart_reason.append("unit test")

    server._exit_for_restart()

    assert exits == [engine_restart.RESTART_EXIT_CODE], "one exit, with the restart code"
    marker = engine_restart.marker_path(tmp_path)
    assert marker.read_text(encoding="utf-8") == "unit test"


def test_the_marker_is_consumed_once_by_the_launcher(tmp_path):
    engine_restart.note_restart(tmp_path, "downloader updated")
    assert engine_restart.consume_restart_marker(tmp_path) == "downloader updated"
    assert engine_restart.consume_restart_marker(tmp_path) is None


def test_the_updater_never_asks_for_a_restart_any_more(monkeypatch, tmp_path):
    """A release is recorded, nothing restarts the engine mid-session.

    The install happens at the next start; the footer button is the only way to
    restart now, so the engine must not wire any callback that asks for one.
    """
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: tmp_path / "cfg")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)

    from fastapi.testclient import TestClient
    with TestClient(server.app):
        pass

    assert engine_updates.on_release_available is engine_updates._ignore_release, (
        "nothing is wired to ask for a restart"
    )
    assert not hasattr(engine_updates, "_ask_for_restart")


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
    monkeypatch.setattr(server, "_exit_for_restart", lambda: None)
    with TestClient(server.app) as c:
        assert c.get("/ping").json()["restart_pending"] is False
        assert c.get("/ping").json()["installing"] is False
        asyncio.run(server.engine_restart_endpoint(body=None, **AUTH))
        assert c.get("/ping").json()["restart_pending"] is True
