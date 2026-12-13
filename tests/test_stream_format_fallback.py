"""Playback must not die on a format the video does not offer.

The engine picks the format itself from info["formats"], so yt-dlp must not do
its own selection: with a pinned android client some videos offer only formats
the default selector rejects, and yt-dlp then fails the whole extraction with
"Requested format is not available" (the 400 the user hit on BNymYygdPZM).

The same pinning can also succeed and still leave nothing playable: the android
client answers with storyboards alone, or with SABR entries that carry no URL.
That is the "No audio format found for this video" 400 the user hit on every
video, so a client that returns no playable audio is a miss and the next client
set is tried.
"""
import copy

from fastapi.testclient import TestClient
import pytest

import server

H = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
VIDEO = "BNymYygdPZM"
FORMAT_ERROR = (
    "ERROR: [youtube] BNymYygdPZM: Requested format is not available. "
    "Use --list-formats for a list of available formats"
)

INFO = {
    "title": "Test video",
    "uploader": "Uploader",
    "duration": 12,
    "formats": [
        {
            "format_id": "18", "ext": "mp4", "acodec": "mp4a.40.2", "vcodec": "avc1.42001E",
            "abr": 96, "url": "https://cdn.example/18", "protocol": "https",
            "http_headers": {},
        },
        {
            "format_id": "251", "ext": "webm", "acodec": "opus", "vcodec": "none",
            "abr": 130, "url": "https://cdn.example/251", "protocol": "https",
            "http_headers": {},
        },
    ],
}


@pytest.fixture(autouse=True)
def clean_cache():
    server._stream_url_cache.clear()
    yield
    server._stream_url_cache.clear()


@pytest.fixture
def client():
    return TestClient(server.app)


def make_ydl(behaviour):
    """A yt-dlp stand-in. behaviour(opts) returns info or raises."""
    calls = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = dict(opts)
            calls.append(self.opts)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=False):
            return behaviour(self.opts)

    return FakeYDL, calls


def test_stream_asks_ytdlp_for_every_format(monkeypatch, client):
    """yt-dlp must not select a format: that is where the 400 came from."""
    def behaviour(opts):
        if opts.get("format") != "all":
            raise RuntimeError(FORMAT_ERROR)
        return copy.deepcopy(INFO)

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "play_url" in body and body["current_format_id"] == "18"
    assert calls, "yt-dlp was used"
    assert all(call.get("format") == "all" for call in calls), "every extraction asks for all formats"


def test_stream_retries_without_the_android_pin_on_a_format_error(monkeypatch, client):
    """If a video still trips format selection, the unpinned client is tried."""
    def behaviour(opts):
        pinned = "extractor_args" in opts
        if pinned:
            raise RuntimeError(FORMAT_ERROR)
        return copy.deepcopy(INFO)

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 200, response.text
    assert len(calls) == 2, "one pinned attempt, then one without"
    assert "extractor_args" in calls[0]
    assert "extractor_args" not in calls[1]


def test_stream_reports_a_clear_error_when_no_audio_format_exists(monkeypatch, client):
    """Every format states it carries no audio: that is about the video, and
    the page says so instead of blaming the connection."""
    def behaviour(opts):
        info = copy.deepcopy(INFO)
        info["formats"] = [dict(info["formats"][1], acodec="none", vcodec="avc1")]
        return info

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail == "STREAM_NO_AUDIO_TRACK"
    assert len(calls) == len(server.PLAYBACK_CLIENT_ATTEMPTS) + 1, "every client, then one resolved attempt"


def test_stream_falls_back_when_a_client_returns_storyboards_only(monkeypatch, client):
    """The android client answers with storyboards alone: the next client set runs.

    This is the shape that produced "No audio format found for this video" on
    every video: the extraction succeeded, so the old code returned it, and
    select_audio_format had nothing to pick.
    """
    storyboards = {
        "title": "Test video",
        "formats": [
            {
                "format_id": "sb0", "ext": "mhtml", "acodec": "none", "vcodec": "none",
                "url": "https://cdn.example/sb0", "protocol": "mhtml", "http_headers": {},
            },
        ],
    }

    def behaviour(opts):
        if "extractor_args" in opts:  # the android pin: nothing playable
            return copy.deepcopy(storyboards)
        return copy.deepcopy(INFO)

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 200, response.text
    assert response.json()["current_format_id"] == "18"
    assert len(calls) == 2, "the pinned client, then the default clients"
    assert "extractor_args" in calls[0] and "extractor_args" not in calls[1]


def test_stream_resolves_one_stream_when_no_client_lists_audio(monkeypatch, client):
    """Last resort: yt-dlp resolves a single track itself instead of answering 400."""
    empty = {"title": "Test video", "formats": []}
    resolved = {
        "title": "Test video", "format_id": "251", "ext": "webm", "abr": 130,
        "url": "https://cdn.example/resolved", "protocol": "https", "http_headers": {},
    }

    def behaviour(opts):
        if opts.get("format") == "bestaudio/best":
            return copy.deepcopy(resolved)
        return copy.deepcopy(empty)

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 200, response.text
    assert response.json()["current_format_id"] == "251"
    assert any(call.get("format") == "bestaudio/best" for call in calls)


def test_stream_ignores_a_resolved_manifest(monkeypatch, client):
    """A resolved m3u8 is a playlist, not a media file: keep the 400."""
    empty = {"title": "Test video", "formats": []}
    manifest = {
        "title": "Test video", "format_id": "hls-720", "ext": "mp4",
        "url": "https://cdn.example/live/index.m3u8", "protocol": "m3u8_native",
        "http_headers": {},
    }

    def behaviour(opts):
        if opts.get("format") == "bestaudio/best":
            return copy.deepcopy(manifest)
        return copy.deepcopy(empty)

    fake, _ = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    # No format list at all, so nothing is claimed about the video itself.
    monkeypatch.setattr(server, "downloader_behind", lambda: None)
    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 400
    assert response.json()["detail"] == "STREAM_NO_AUDIO"


def test_client_retryable_classification():
    """Client-shaped failures move to the next client; a dead video does not."""
    assert server._is_client_retryable_error(RuntimeError(FORMAT_ERROR))
    assert server._is_client_retryable_error(RuntimeError(
        "ERROR: [youtube] X: Sign in to confirm you\u2019re not a bot"
    ))
    assert server._is_client_retryable_error(RuntimeError(
        "ERROR: [youtube] X: The following content is not available on this app"
    ))
    assert not server._is_client_retryable_error(RuntimeError(
        "ERROR: [youtube] X: This video is unavailable"
    ))
    assert not server._is_client_retryable_error(RuntimeError(
        "ERROR: [youtube] X: Private video. Sign in if you have been granted access"
    ))


def test_stream_does_not_retry_a_real_failure(monkeypatch, client):
    """A video that is genuinely unavailable must fail once, not twice."""
    def behaviour(opts):
        raise RuntimeError("ERROR: [youtube] BNymYygdPZM: This video is unavailable")

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 400
    assert "unavailable" in response.json()["detail"]
    assert len(calls) == 1, "no pointless retry for a non-format error"


def test_format_selection_error_detector():
    assert server._is_format_selection_error(RuntimeError(FORMAT_ERROR))
    assert server._is_format_selection_error(RuntimeError("Requested format not available"))
    assert server._is_format_selection_error(RuntimeError("No video formats found"))
    assert not server._is_format_selection_error(RuntimeError("This video is unavailable"))
    assert not server._is_format_selection_error(RuntimeError("HTTP Error 403: Forbidden"))


# ── which "no playable audio" this is, and what the page can do about it ──

def test_no_audio_code_names_the_downloader_when_an_update_is_waiting(monkeypatch):
    monkeypatch.setattr(
        server.engine_updates, "state_summary",
        lambda: {"installed": "2026.12.6", "pending_restart": True},
    )
    assert server.stream_no_audio_code() == "STREAM_NO_AUDIO_DOWNLOADER"


def test_no_audio_code_names_the_downloader_when_it_is_old(monkeypatch):
    monkeypatch.setattr(
        server.engine_updates, "state_summary",
        lambda: {"installed": "2020.1.1", "pending_restart": False},
    )
    monkeypatch.setattr(server, "ytdlp_age_days", lambda *a, **k: 400)
    assert server.stream_no_audio_code() == "STREAM_NO_AUDIO_DOWNLOADER"


def test_no_audio_code_blames_the_video_only_when_every_format_says_so(monkeypatch):
    monkeypatch.setattr(server, "downloader_behind", lambda: None)
    video_only = [
        {"format_id": "137", "ext": "mp4", "acodec": "none", "vcodec": "avc1",
         "url": "https://cdn.example/137"},
    ]
    assert server.stream_no_audio_code(formats=video_only) == "STREAM_NO_AUDIO_TRACK"

    # An unknown codec is not evidence: the card must not claim the video is silent.
    unknown = [{"format_id": "x", "ext": "mp4", "acodec": None, "vcodec": None,
                "url": "https://cdn.example/x"}]
    assert server.stream_no_audio_code(formats=unknown) == "STREAM_NO_AUDIO"

    # Storyboards are not the video's audio list either.
    boards = [{"format_id": "sb", "ext": "mhtml", "acodec": "none",
               "vcodec": "none", "url": "https://cdn.example/sb"}]
    assert server.stream_no_audio_code(formats=boards) == "STREAM_NO_AUDIO"


def test_no_audio_code_stays_generic_when_nothing_is_known(monkeypatch):
    monkeypatch.setattr(server, "downloader_behind", lambda: None)
    assert server.stream_no_audio_code() == "STREAM_NO_AUDIO"


def test_a_rolled_back_downloader_is_named_as_the_cause(monkeypatch):
    monkeypatch.setattr(server, "downloader_behind", lambda: None)
    assert server.stream_no_audio_code(rolled_back="2026.10.26") == (
        "STREAM_NO_AUDIO_DOWNLOADER"
    )


def test_the_failure_is_logged_with_the_code_and_what_each_client_said(monkeypatch, client, caplog):
    """The line to ask him for when the card is not enough."""
    empty = {"title": "Test video", "formats": []}

    def behaviour(opts):
        return copy.deepcopy(empty)

    fake, _ = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)
    monkeypatch.setattr(server, "downloader_behind", lambda: None)
    with caplog.at_level("WARNING", logger="uvicorn.error"):
        client.get(f"/stream/{VIDEO}", headers=H)
    text = caplog.text
    assert "STREAM_NO_AUDIO for " + VIDEO in text
    assert "clients:" in text and "none playable as audio" in text


# ── the audio path can never be handed a stream with no audio ────────────

def test_playback_only_ever_picks_a_format_that_has_audio():
    """A video-only format list cannot become a "chosen" playback format.

    /stream picks the stream itself (select_audio_format), so nothing that
    comes from a download or a batch selector can put a silent stream in the
    player.
    """
    video_only = [
        {"format_id": "137", "ext": "mp4", "acodec": "none", "vcodec": "avc1",
         "height": 1080, "url": "https://cdn.example/137"},
        {"format_id": "248", "ext": "webm", "acodec": "none", "vcodec": "vp9",
         "height": 1080, "url": "https://cdn.example/248"},
    ]
    chosen, ordered = server.select_audio_format({"formats": video_only}, None)
    assert chosen is None and ordered == []


def test_playback_falls_back_to_a_muxed_file_that_carries_audio():
    muxed_only = [
        {"format_id": "18", "ext": "mp4", "acodec": "mp4a.40.2", "vcodec": "avc1",
         "abr": 96, "url": "https://cdn.example/18"},
    ]
    chosen, _ = server.select_audio_format({"formats": muxed_only}, None)
    assert chosen and chosen["format_id"] == "18"


def test_a_batch_selector_cannot_reach_the_playback_path():
    """The playlist fix builds selectors for downloads only; /stream takes its
    format from the query string and picks by codec itself."""
    source = open(server.__file__, encoding="utf-8").read()
    stream_body = source.split('def get_stream(', 1)[1].split('def require_media_auth', 1)[0]
    assert "batch_format_selector" not in stream_body
    assert "format_spec" not in stream_body
