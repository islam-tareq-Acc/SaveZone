"""Playback must not die on a format the video does not offer.

The engine picks the format itself from info["formats"], so yt-dlp must not do
its own selection: with a pinned android client some videos offer only formats
the default selector rejects, and yt-dlp then fails the whole extraction with
"Requested format is not available" (the 400 the user hit on BNymYygdPZM).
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
    def behaviour(opts):
        info = copy.deepcopy(INFO)
        info["formats"] = [dict(info["formats"][1], acodec="none", vcodec="avc1")]
        return info

    fake, _ = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 400
    assert response.json()["detail"] == "No audio format found for this video"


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
