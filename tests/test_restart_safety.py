"""A restart waits for the two things it would cut in half, and only ever
happens when something can bring the engine back.

The reviewer's three points, one test each: the playback/download cut-off, the
supervisor assumption, and the "restarting" that stayed stuck on a paused
download. The footer button is the fourth: it asks for the same thing a person
would ask for, and gets the same rules.
"""
import asyncio

import pytest

import engine_restart
import server

AUTH = {"x_savezone_auth": server.API_AUTH_TOKEN}
# Over HTTP the header name is literal, so it needs its dashes: the dict
# above is for calling the handlers directly with keyword arguments.
HTTP_AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    server._restart_requested.clear()
    server._restart_committed.clear()
    server._restart_reason.clear()
    server._restart_watcher_started = False
    server.ACTIVE_DOWNLOADS.clear()
    monkeypatch.setattr(server, "STATE_DIR", tmp_path)
    monkeypatch.setattr(server, "_active_audio_streams", 0)
    monkeypatch.setenv("SAVEZONE_SUPERVISED", "1")
    yield
    server._restart_requested.clear()
    server._restart_committed.clear()
    server._restart_reason.clear()
    server._restart_watcher_started = False
    server.ACTIVE_DOWNLOADS.clear()


def run_watcher(monkeypatch):
    """Run the watcher once with time and exit stubbed; return what it did."""
    exits = []
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)
    monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
    monkeypatch.setattr(server.logging, "shutdown", lambda: None)
    server._restart_reason.append("unit test")
    server._restart_watcher()
    return exits


# ── 1. never exits while a download is running ───────────────────────────


def test_a_working_download_postpones_the_restart(monkeypatch):
    states = iter(["in_progress", "in_progress", "finished"])
    monkeypatch.setattr(
        server, "active_download_count",
        lambda: 1 if next(states, "finished") == "in_progress" else 0,
    )
    exits = run_watcher(monkeypatch)
    assert exits == [engine_restart.RESTART_EXIT_CODE], "exits only after the download is done"


def test_the_request_says_what_it_is_waiting_for(monkeypatch):
    server.ACTIVE_DOWNLOADS["dl"] = {"state": "in_progress"}
    result = server.request_engine_restart("downloader updated")
    assert result["status"] == "waiting"
    assert result["supervised"] is True
    assert any("download" in blocker for blocker in result["blockers"]), result["blockers"]
    assert server.restart_pending() is True


# ── 2. never exits while audio is playing, and applies itself when it stops ──


def test_playback_postpones_the_restart_and_then_it_goes(monkeypatch):
    """The restart applies at the first safe moment, with no user action."""
    playing = {"now": 2}
    monkeypatch.setattr(server, "playback_stream_count", lambda: playing["now"])
    seen = []

    def fake_sleep(_seconds):
        seen.append(server.playback_stream_count())
        playing["now"] = 0  # the browser stopped reading: playback ended

    monkeypatch.setattr(server.time, "sleep", fake_sleep)
    exits = []
    monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
    monkeypatch.setattr(server.logging, "shutdown", lambda: None)
    server._restart_reason.append("downloader updated")

    server._restart_watcher()

    assert seen, "it waited while audio was playing"
    assert exits == [engine_restart.RESTART_EXIT_CODE]


def test_the_relay_counts_playback_while_it_is_open():
    """Playback is counted from the relay, so it stops counting when it ends."""
    class Upstream:
        def __init__(self):
            self.chunks = [b"a", b"b", b""]

        def read(self, _size):
            return self.chunks.pop(0)

        def close(self):
            pass

    before = server.playback_stream_count()
    gen = server._relay_upstream(Upstream())
    assert next(gen) == b"a"
    assert server.playback_stream_count() == before + 1
    list(gen)
    assert server.playback_stream_count() == before, "closing the stream stops counting"


# ── 3. without a supervisor it never exits ───────────────────────────────


def test_without_a_supervisor_it_stays_up_and_reports_the_update(monkeypatch):
    monkeypatch.delenv("SAVEZONE_SUPERVISED", raising=False)
    exits = []
    monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
    monkeypatch.setattr(server, "_restart_watcher", lambda: exits.append("watcher ran"))

    result = server.request_engine_restart("downloader updated")

    assert result["supervised"] is False
    assert result["status"] == "pending"
    assert exits == [], "nothing may exit, and the watcher must not even start"
    assert server.restart_pending() is False, "a request nothing can carry out is not recorded"
    assert server.restart_committed() is False


def test_the_watcher_refuses_to_exit_without_a_supervisor(monkeypatch):
    """Even if it was started, it will not take the engine down."""
    monkeypatch.delenv("SAVEZONE_SUPERVISED", raising=False)
    exits = run_watcher(monkeypatch)
    assert exits == []


# ── 4. a paused download never holds the restart hostage ─────────────────


def test_a_paused_download_does_not_block_the_restart(monkeypatch):
    server.ACTIVE_DOWNLOADS["paused-one"] = {"state": "paused"}
    assert server.restart_blockers() == [], "paused work is not work in progress"
    exits = run_watcher(monkeypatch)
    assert exits == [engine_restart.RESTART_EXIT_CODE]


def test_a_paused_download_with_a_running_one_still_waits(monkeypatch):
    server.ACTIVE_DOWNLOADS["paused-one"] = {"state": "paused"}
    server.ACTIVE_DOWNLOADS["running"] = {"state": "in_progress"}
    blockers = server.restart_blockers()
    assert len(blockers) == 1 and "download" in blockers[0]


# ── 5. the footer button asks for the same thing, under the same rules ───


def test_the_footer_button_restarts_immediately_when_idle(monkeypatch):
    started = []
    monkeypatch.setattr(server, "_restart_watcher", lambda: started.append(True))
    result = asyncio.run(server.engine_restart_endpoint(body={"reason": "from the popup"}, **AUTH))
    assert result["status"] == "restarting"
    assert result["supervised"] is True
    assert started == [True]
    assert server.restart_pending() is True


def test_the_footer_button_waits_when_audio_is_playing(monkeypatch):
    monkeypatch.setattr(server, "_restart_watcher", lambda: None)
    monkeypatch.setattr(server, "playback_stream_count", lambda: 1)
    result = asyncio.run(server.engine_restart_endpoint(body={"reason": "from the popup"}, **AUTH))
    assert result["status"] == "waiting"
    assert any("playing" in blocker for blocker in result["blockers"])


def test_the_updater_uses_the_same_path_as_the_button(monkeypatch, tmp_path):
    """An installed update asks for the restart exactly the way the button does."""
    from fastapi.testclient import TestClient

    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: tmp_path / "cfg")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)
    with TestClient(server.app):
        pass
    server.ACTIVE_DOWNLOADS["dl"] = {"state": "in_progress"}
    seen = []
    monkeypatch.setattr(server, "_restart_watcher", lambda: seen.append(True))
    result = server.engine_updates.on_release_available({"status": "available", "to": "2026.12.12"})
    assert result["status"] == "waiting", "an update never cuts a download either"
    assert seen == [True], "the watcher is waiting in the background"


# ── 6. the gate closes on the commit, never on the wait ──────────────────
# The reviewer's two points: an engine that can never restart must never close
# its links, and an engine that is only waiting for playback to stop must keep
# serving until the moment it really goes.


@pytest.fixture
def endpoints(monkeypatch, tmp_path):
    """The three gated endpoints with their real work stubbed out."""
    from fastapi.testclient import TestClient

    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)
    monkeypatch.setattr(server, "resolve_link_url", lambda url: url)
    monkeypatch.setattr(server, "ensure_link_allowed", lambda url: None)
    monkeypatch.setattr(server, "is_adult_result", lambda info: False)
    monkeypatch.setattr(server, "extract_link_info", lambda url, **k: {"title": "T"})
    monkeypatch.setattr(
        server, "collect_and_dedupe_formats",
        lambda info: {"audio_formats": [], "video_formats": [],
                      "audio_formats_all": [], "video_formats_all": []},
    )
    monkeypatch.setattr(server, "begin_download_entry", lambda *a, **k: ("dl-1", False))
    monkeypatch.setattr(server, "run_single_download", lambda *a, **k: None)
    monkeypatch.setattr(
        server, "extract_playlist_entries",
        lambda *a, **k: ("PL", [{"video_id": "abc12345678", "title": "one"}]),
    )
    monkeypatch.setattr(server, "playlist_batch_worker", lambda *a, **k: None)
    with server._batches_lock:
        server.PLAYLIST_BATCHES.clear()
    with TestClient(server.app) as client:
        yield client
    # The batch a served request creates never runs here (the worker is stubbed),
    # so it would sit in the registry and answer 409 to the next test's playlist.
    with server._batches_lock:
        server.PLAYLIST_BATCHES.clear()


def _statuses(client):
    """The three gated endpoints, each asked for the smallest real thing.

    The batch registry is emptied first: a running batch answers 409 of its own,
    and that must never be mistaken for the restart gate closing.
    """
    with server._batches_lock:
        server.PLAYLIST_BATCHES.clear()
    return {
        "formats": client.get(
            "/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=HTTP_AUTH
        ).status_code,
        "download": client.get(
            "/link/start", params={"url": "https://clips.example.com/watch/abc"}, headers=HTTP_AUTH
        ).status_code,
        "playlist": client.post(
            "/playlist/start", json={"playlist_id": "PLabcdefghij", "kind": "audio"}, headers=HTTP_AUTH
        ).status_code,
    }


def test_an_unsupervised_engine_keeps_serving_links(endpoints, monkeypatch):
    """No launcher means no restart, so the gate must never close."""
    monkeypatch.delenv("SAVEZONE_SUPERVISED", raising=False)

    assert _statuses(endpoints) == {"formats": 200, "download": 200, "playlist": 200}

    server.request_engine_restart("downloader update available")

    assert server.restart_pending() is False, "nothing is on its way when nothing can carry it out"
    assert server.restart_committed() is False
    assert _statuses(endpoints) == {"formats": 200, "download": 200, "playlist": 200}, (
        "an engine that can never restart must not refuse work for the rest of its life"
    )


def test_a_waiting_restart_keeps_serving_and_the_commit_closes_the_door(endpoints, monkeypatch):
    """Waiting for playback is not the moment: the files are not being swapped."""
    playing = {"now": 1}
    monkeypatch.setattr(server, "playback_stream_count", lambda: playing["now"])
    real_watcher = server._restart_watcher
    # The request must not start its own thread here: this test drives the
    # watcher itself so it can see the moment it commits.
    monkeypatch.setattr(server, "_restart_watcher", lambda: None)

    result = server.request_engine_restart("downloader update available")
    assert result["status"] == "waiting"
    assert _statuses(endpoints) == {"formats": 200, "download": 200, "playlist": 200}, (
        "a video playing must not turn into links that answer 409"
    )

    # Playback ends: the watcher now decides to go.
    seen = []

    def fake_sleep(_seconds):
        playing["now"] = 0
        seen.append(server.restart_committed())

    monkeypatch.setattr(server.time, "sleep", fake_sleep)
    monkeypatch.setattr(server.os, "_exit", lambda code: seen.append(code))
    monkeypatch.setattr(server.logging, "shutdown", lambda: None)
    monkeypatch.setattr(server.engine_updates, "apply_pending_install", lambda: {"status": "nothing"})

    real_watcher()

    assert seen[0] is False, "it was not committed while it was still waiting"
    assert server.restart_committed() is True, "it commits once nothing is playing or downloading"
    assert _statuses(endpoints) == {"formats": 409, "download": 409, "playlist": 409}, (
        "the door closes for the file swap and stays closed"
    )
