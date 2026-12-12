"""Every failure with a sentence, every duplicate click, every mix capped.

These cover the fixes made after the problem inventory: the codes the popup
turns into plain sentences, the cookie file that now holds several sites, the
duplicate guard, the mix cap, the rate-limit retry, and the two startup facts
(ffmpeg present, port already taken).
"""

import socket
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    server.ACTIVE_DOWNLOADS.clear()
    server.PLAYLIST_BATCHES.clear()
    yield tmp_path
    server.ACTIVE_DOWNLOADS.clear()
    server.PLAYLIST_BATCHES.clear()


# ── the sentences ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "message,code",
    [
        ("ERROR: [youtube] x: This video is protected by DRM", "DRM_PROTECTED"),
        ("ERROR: [youtube] x: Sign in to confirm your age", "AGE_RESTRICTED"),
        ("ERROR: The playlist is private", "PRIVATE_PLAYLIST"),
        ("ERROR: [youtube] x: This live event will begin in 3 hours", "LIVE_STREAM"),
        ("ERROR: Unsupported URL: https://example.com/post", "NO_MEDIA"),
        ("ERROR: ffmpeg is not installed. Please install it", "NO_FFMPEG"),
        ("ERROR: HTTP Error 429: Too Many Requests", "RATE_LIMITED"),
    ],
)
def test_each_known_failure_becomes_its_own_code(env, message, code):
    assert server.classify_engine_error(message) == code


def test_the_bot_check_is_a_sign_in_only_when_no_cookie_file_exists(env):
    assert server.classify_engine_error(
        "ERROR: [youtube] x: Sign in to confirm you're not a bot"
    ) == "SIGN_IN_REQUIRED"
    path = server.session_cookies_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    assert server.classify_engine_error(
        "ERROR: [youtube] x: Sign in to confirm you're not a bot"
    ) == "SESSION_EXPIRED"


def test_a_drm_message_is_not_mistaken_for_a_bot_check(env):
    # Order matters: the specific cause must win over the generic sign-in text.
    text = "ERROR: [youtube] x: Sign in to confirm you're not a bot. DRM protected."
    assert server.classify_engine_error(text) == "DRM_PROTECTED"


# ── cookies for more than YouTube ────────────────────────────────────────


def test_posting_another_sites_cookies_keeps_youtubes(env):
    client = TestClient(server.app)
    youtube = [{"name": "SID", "value": "abc", "domain": ".youtube.com",
                "path": "/", "secure": True, "hostOnly": False,
                "expirationDate": 4102444800}]
    soundcloud = [{"name": "oauth_token", "value": "sc", "domain": ".soundcloud.com",
                   "path": "/", "secure": True, "hostOnly": False,
                   "expirationDate": 4102444800}]
    assert client.post("/settings/session-cookies", json={"site": "youtube.com", "cookies": youtube}, headers=AUTH).status_code == 200
    assert client.post("/settings/session-cookies", json={"site": "soundcloud.com", "cookies": soundcloud}, headers=AUTH).status_code == 200

    text = server.session_cookies_path().read_text(encoding="utf-8")
    assert "youtube.com" in text and "SID" in text
    assert "soundcloud.com" in text and "oauth_token" in text


def test_posting_the_same_site_again_replaces_instead_of_duplicating(env):
    client = TestClient(server.app)
    first = [{"name": "SID", "value": "old", "domain": ".youtube.com",
              "path": "/", "secure": True, "hostOnly": False,
              "expirationDate": 4102444800}]
    second = [{"name": "SID", "value": "new", "domain": ".youtube.com",
               "path": "/", "secure": True, "hostOnly": False,
               "expirationDate": 4102444800}]
    client.post("/settings/session-cookies", json={"site": "youtube.com", "cookies": first}, headers=AUTH)
    client.post("/settings/session-cookies", json={"site": "youtube.com", "cookies": second}, headers=AUTH)
    lines = [ln for ln in server.session_cookies_path().read_text(encoding="utf-8").splitlines()
             if ln and not ln.startswith("#")]
    sid_lines = [ln for ln in lines if ln.split("\t")[-2] == "SID"]
    assert len(sid_lines) == 1
    assert sid_lines[0].endswith("\tnew")


# ── no double downloads ─────────────────────────────────────────────────


def test_a_second_identical_download_is_refused_not_restarted(env):
    dl_id, _ = server.begin_download_entry("abc12345678", "140", "Song.m4a")
    found = server.find_duplicate_download("abc12345678", None, "140")
    assert found == dl_id


def test_a_different_format_is_a_different_download(env):
    server.begin_download_entry("abc12345678", "140", "Song.m4a")
    assert server.find_duplicate_download("abc12345678", None, "251") is None


def test_a_finished_download_does_not_block_a_new_one(env):
    dl_id, _ = server.begin_download_entry("abc12345678", "140", "Song.m4a")
    server.ACTIVE_DOWNLOADS[dl_id]["state"] = "finished"
    assert server.find_duplicate_download("abc12345678", None, "140") is None


# ── mixes are capped ────────────────────────────────────────────────────


def test_a_mix_is_capped_before_a_single_video_is_queued(env, monkeypatch):
    seen = {}

    def fake_entries(playlist_id, start, end):
        seen["end"] = end
        return "Mix", [
            {"video_id": f"v{i:09d}", "title": f"T{i}"} for i in range(server.MIX_MAX_ITEMS)
        ]

    monkeypatch.setattr(server, "extract_playlist_entries", fake_entries)
    monkeypatch.setattr(server, "playlist_batch_worker", lambda batch_id: None)
    client = TestClient(server.app)
    res = client.post(
        "/playlist/start",
        json={"playlist_id": "RDxyz1234567", "kind": "audio"},
        headers=AUTH,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["is_mix"] is True and body["capped"] is True
    assert seen["end"] == server.MIX_MAX_ITEMS


def test_an_ordinary_playlist_is_not_capped(env, monkeypatch):
    monkeypatch.setattr(
        server, "extract_playlist_entries",
        lambda pid, start, end: ("List", [{"video_id": "abc12345678", "title": "One"}]),
    )
    monkeypatch.setattr(server, "playlist_batch_worker", lambda batch_id: None)
    client = TestClient(server.app)
    body = client.post(
        "/playlist/start", json={"playlist_id": "PLabc123456", "kind": "audio"}, headers=AUTH
    ).json()
    assert body["is_mix"] is False and body["capped"] is False


# ── the two startup facts ───────────────────────────────────────────────


def test_ping_reports_whether_ffmpeg_is_there(env):
    body = TestClient(server.app).get("/ping").json()
    assert isinstance(body.get("ffmpeg_ok"), bool)


def test_a_taken_port_is_detected(env):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        assert server._port_in_use(port) is True
    assert server._port_in_use(port) is False


def test_the_rate_limit_predicate_matches_what_yt_dlp_says(env):
    assert server.is_rate_limited("ERROR: HTTP Error 429: Too Many Requests")
    assert not server.is_rate_limited("ERROR: Video unavailable")


def test_best_audio_asks_for_m4a_first_so_the_file_plays_anywhere(env, monkeypatch):
    seen = {}

    class FakeYDL:
        def __init__(self, opts):
            seen["format"] = opts.get("format")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def download(self, urls):
            raise RuntimeError("stop here: the selector was recorded")

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    with pytest.raises(Exception):
        server.run_single_download("dl-1", "abc12345678", "bestaudio", "Song.m4a")
    assert seen["format"].startswith("bestaudio[ext=m4a]")


# ── a stale player response is refreshed, not blamed on the user ─────────


def test_a_stale_player_answer_gets_its_own_code(env):
    text = "ERROR: [youtube] x: The page needs to be reloaded"
    assert server.classify_engine_error(text) == server.PAGE_STALE


def test_a_stale_player_answer_is_retried_with_another_client(env):
    """The first client failing on stale data must not end the attempt."""
    exc = RuntimeError("The page needs to be reloaded")
    assert server._is_client_retryable_error(exc) is True


def test_a_dead_video_is_still_not_retried(env):
    exc = RuntimeError("This video is unavailable")
    assert server._is_client_retryable_error(exc) is False


def test_the_playback_error_carries_the_code_not_the_raw_reason(env):
    exc = RuntimeError("The page needs to be reloaded")
    err = server.NoPlayableAudioError("abc12345678", ["default: stale"], exc)
    assert str(err) == server.PAGE_STALE


def test_the_stream_endpoint_answers_with_the_code(env, monkeypatch):
    def boom(video_id):
        raise server.NoPlayableAudioError(
            video_id, ["default: stale"], RuntimeError("The page needs to be reloaded")
        )

    monkeypatch.setattr(server, "_extract_info_for_stream", boom)
    res = TestClient(server.app).get("/stream/abc12345678", headers=AUTH)
    assert res.status_code == 400
    assert res.json()["detail"] == server.PAGE_STALE
