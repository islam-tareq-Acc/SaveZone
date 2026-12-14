"""The restart rules, now that the footer button is the only way it happens.

An update is installed at the next engine start, before any yt-dlp work is
served. Nothing restarts the engine on its own mid-session, nothing counts
playback, and a running download is the one thing the button will not cut.
"""
import pytest
from fastapi.testclient import TestClient

import engine_restart
import server

AUTH = {"x_savezone_auth": server.API_AUTH_TOKEN}
# Over HTTP the header name is literal, so it needs its dashes: the dict above
# is for calling the handlers directly with keyword arguments.
HTTP_AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    server._restart_requested.clear()
    server._restart_going.clear()
    server._restart_reason.clear()
    server._restart_watcher_started = False
    server._set_install_in_progress(False)
    server.ACTIVE_DOWNLOADS.clear()
    monkeypatch.setattr(server, "STATE_DIR", tmp_path)
    monkeypatch.setenv("SAVEZONE_SUPERVISED", "1")
    yield
    server._restart_requested.clear()
    server._restart_going.clear()
    server._restart_reason.clear()
    server._restart_watcher_started = False
    server._set_install_in_progress(False)
    server.ACTIVE_DOWNLOADS.clear()


@pytest.fixture
def endpoints(monkeypatch, tmp_path):
    """The yt-dlp entry points with their real work stubbed out."""
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)
    monkeypatch.setattr(server, "resolve_link_url", lambda url: url)
    monkeypatch.setattr(server, "ensure_link_allowed", lambda url: None)
    monkeypatch.setattr(server, "is_adult_result", lambda info: False)
    monkeypatch.setattr(server, "extract_link_info", lambda url, **k: {"title": "T"})
    monkeypatch.setattr(server, "extract_youtube_info", lambda vid: ({"title": "T"}, None))
    monkeypatch.setattr(server, "collect_and_dedupe_formats", lambda info: {
        "audio_formats": [], "video_formats": [],
        "audio_formats_all": [], "video_formats_all": [],
    })
    monkeypatch.setattr(server, "begin_download_entry", lambda *a, **k: ("dl-1", False))
    monkeypatch.setattr(server, "run_single_download", lambda *a, **k: None)
    monkeypatch.setattr(server, "extract_playlist_entries",
                        lambda *a, **k: ("PL", [{"video_id": "abc12345678", "title": "one"}]))
    monkeypatch.setattr(server, "playlist_batch_worker", lambda *a, **k: None)
    with server._batches_lock:
        server.PLAYLIST_BATCHES.clear()
    with TestClient(server.app) as client:
        yield client
    with server._batches_lock:
        server.PLAYLIST_BATCHES.clear()


def _statuses(client):
    """Every yt-dlp entry point, each asked for the smallest real thing."""
    with server._batches_lock:
        server.PLAYLIST_BATCHES.clear()
    return {
        "formats": client.get("/formats/dQw4w9WgXcQ", headers=HTTP_AUTH).status_code,
        "link_formats": client.get(
            "/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=HTTP_AUTH
        ).status_code,
        "link_start": client.get(
            "/link/start", params={"url": "https://clips.example.com/watch/abc"}, headers=HTTP_AUTH
        ).status_code,
        "playlist": client.post(
            "/playlist/start", json={"playlist_id": "PLabcdefghij", "kind": "audio"}, headers=HTTP_AUTH
        ).status_code,
    }


# ── 1. the button is the only restart, and it never cuts a download ───────


def test_the_button_restarts_when_nothing_is_downloading(monkeypatch):
    started = []
    monkeypatch.setattr(server, "_drain_then_restart", lambda: started.append(True))

    result = server.request_engine_restart("downloader update available")

    assert result["status"] == "restarting"
    assert result["supervised"] is True
    assert started == [True], "it leaves, and it does so in its own thread"
    assert server.restart_pending() is True


def test_a_working_download_is_drained_not_refused(monkeypatch):
    server.ACTIVE_DOWNLOADS["dl"] = {"state": "in_progress"}
    started = []
    monkeypatch.setattr(server, "_drain_then_restart", lambda: started.append(True))

    result = server.request_engine_restart("downloader update available")

    assert result["status"] == "waiting", "it says it is waiting, it does not refuse"
    assert result["downloads"] == 1
    assert started == [True], "the drain runs and leaves when the download is done"


def test_the_wait_ends_when_the_last_download_finishes(monkeypatch, tmp_path):
    """The reviewer's rule: in-progress drains, then the engine restarts."""
    counts = iter([2, 1, 0])
    monkeypatch.setattr(server, "active_download_count", lambda: next(counts, 0))
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)
    exits = []
    monkeypatch.setattr(server, "_exit_for_restart", lambda: exits.append(True))
    server._restart_reason.append("unit test")

    server._drain_then_restart()

    assert exits == [True], "it leaves by itself once the queue is empty"
    assert server.restart_going() is True, "and only then does the door close"


def test_paused_and_finished_downloads_do_not_block_the_restart(monkeypatch):
    """Only work in progress blocks: the rest is already over."""
    for state in ("paused", "finished", "cancelled", "error", "already_exists"):
        server.ACTIVE_DOWNLOADS[state] = {"state": state}
    started = []
    monkeypatch.setattr(server, "_drain_then_restart", lambda: started.append(True))

    result = server.request_engine_restart("from the footer button")

    assert result["status"] == "restarting", f"a {state} download must not hold it up"
    assert result["downloads"] == 0
    assert started == [True]


def test_the_door_stays_open_while_it_waits(monkeypatch):
    """A waiting press must not turn into links answering 409."""
    server._restart_requested.set()
    assert server.restart_pending() is True
    assert server.restart_going() is False
    server.refuse_if_restarting()  # does not raise: still serving

    server._restart_going.set()
    with pytest.raises(server.HTTPException) as exc:
        server.refuse_if_restarting()
    assert exc.value.status_code == 409


def test_playback_no_longer_holds_anything_up(monkeypatch):
    """The button says playback stops; pressing it is the user's choice."""
    assert not hasattr(server, "playback_stream_count"), "nothing counts playback any more"
    assert not hasattr(server, "_restart_watcher"), "nothing waits in the background any more"
    started = []
    monkeypatch.setattr(server, "_drain_then_restart", lambda: started.append(True))
    assert server.request_engine_restart("from the footer button")["status"] == "restarting"
    assert started == [True]


def test_without_a_supervisor_it_stays_up(monkeypatch):
    monkeypatch.delenv("SAVEZONE_SUPERVISED", raising=False)
    exits = []
    monkeypatch.setattr(server, "_exit_for_restart", lambda: exits.append(True))

    result = server.request_engine_restart("downloader update available")

    assert result["supervised"] is False
    assert result["status"] == "pending"
    assert exits == []
    assert server.restart_pending() is False, "nothing is on its way when nothing can carry it out"


def test_the_footer_endpoint_refuses_without_a_supervisor(monkeypatch):
    monkeypatch.delenv("SAVEZONE_SUPERVISED", raising=False)
    with pytest.raises(server.HTTPException) as exc:
        import asyncio
        asyncio.run(server.engine_restart_endpoint(body={"reason": "button"}, **AUTH))
    assert exc.value.status_code == 409


def test_a_paused_download_is_closed_when_the_restart_is_accepted(monkeypatch):
    server.ACTIVE_DOWNLOADS["paused-one"] = {"state": "paused"}
    monkeypatch.setattr(server, "_drain_then_restart", lambda: None)
    assert server.request_engine_restart("from the footer button")["status"] == "restarting"
    assert server.ACTIVE_DOWNLOADS["paused-one"]["state"] == "cancelled"


# ── 2. the install window: 503 for work, open for the popup ──────────────


def test_the_install_window_closes_every_ytdlp_entry_point(endpoints):
    assert _statuses(endpoints) == {
        "formats": 200, "link_formats": 200, "link_start": 200, "playlist": 200,
    }, "nothing is gated when no install is running"

    server._set_install_in_progress(True)
    assert _statuses(endpoints) == {
        "formats": 503, "link_formats": 503, "link_start": 503, "playlist": 503,
    }, "no yt-dlp work while the files are being swapped"


def test_the_install_window_keeps_the_popup_informed(endpoints):
    server._set_install_in_progress(True)
    ping = endpoints.get("/ping", headers=HTTP_AUTH)
    assert ping.status_code == 200
    assert ping.json()["installing"] is True
    assert endpoints.get("/downloads/status", headers=HTTP_AUTH).status_code == 200


def test_the_503_says_what_is_happening(endpoints):
    server._set_install_in_progress(True)
    body = endpoints.get("/formats/dQw4w9WgXcQ", headers=HTTP_AUTH).json()
    assert "installing the downloader update" in body["detail"]
    assert "moment" in body["detail"]


# ── 3. a recorded release is installed at the next start ─────────────────


def test_a_pending_install_is_started_at_startup(monkeypatch, tmp_path):
    monkeypatch.setattr(server.engine_updates, "pending_install_version", lambda: "2026.12.12")
    ran = []

    class Immediate:
        def __init__(self, target=None, name=None, daemon=None):
            pass

        def start(self):
            ran.append("started")

    monkeypatch.setattr(server.threading, "Thread", Immediate)

    assert server.start_pending_install() is True
    assert ran == ["started"]
    assert server.install_in_progress() is True, "the window is open until the thread closes it"
    server._set_install_in_progress(False)


def test_nothing_recorded_means_no_install_window(monkeypatch):
    monkeypatch.setattr(server.engine_updates, "pending_install_version", lambda: None)
    assert server.start_pending_install() is False
    assert server.install_in_progress() is False


def test_a_failed_startup_install_leaves_the_engine_up(monkeypatch, tmp_path):
    """The old version keeps serving, and the state says install_failed."""
    import json

    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: tmp_path)
    (tmp_path / server.engine_updates.STATE_FILE_NAME).write_text(
        json.dumps({"pending_install": "2026.12.12", "pending_restart": True}), encoding="utf-8"
    )
    monkeypatch.setattr(server.engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(server.engine_updates, "save_backup", lambda v: tmp_path / "backup")
    monkeypatch.setattr(server.engine_updates, "install", lambda v, **k: (False, "pip said no"))
    monkeypatch.setattr(server.engine_updates, "restore_backup", lambda v=None: "2026.12.6")
    monkeypatch.setattr(server.threading, "Thread", _RunsNow)
    server._set_install_in_progress(False)

    assert server.start_pending_install() is True
    state = json.loads((tmp_path / server.engine_updates.STATE_FILE_NAME).read_text(encoding="utf-8"))
    assert state["last_result"] == "install_failed"
    assert state["last_error"]["message"] == "pip said no"
    assert server.install_in_progress() is False, "the window closes even when the install fails"


class _RunsNow:
    """A thread that runs its target immediately, for the startup tests."""

    def __init__(self, target=None, name=None, daemon=None):
        self._target = target

    def start(self):
        self._target()
