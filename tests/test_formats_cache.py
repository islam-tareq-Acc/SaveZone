"""Playback and the download panel ask the same question about one video.

The stream extraction already returns the full format list. /formats reuses
it instead of paying for a second extraction.
"""
import pytest
from fastapi.testclient import TestClient

import server

VIDEO = "dQw4w9WgXcQ"
H = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
INFO = {"title": "t", "formats": [
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a",
     "height": 360, "url": "https://cdn/18", "protocol": "https"},
]}


@pytest.fixture
def client():
    return TestClient(server.app)


@pytest.fixture(autouse=True)
def _clean_cache():
    with server._formats_cache_lock:
        server._formats_cache.clear()
    yield
    with server._formats_cache_lock:
        server._formats_cache.clear()


def test_formats_reuses_the_stream_extraction(client, monkeypatch):
    calls = {"formats": 0, "stream": 0}

    def fake_stream(video_id):
        calls["stream"] += 1
        return INFO

    def fake_formats(video_id):
        calls["formats"] += 1
        return INFO, "android"

    monkeypatch.setattr(server, "_extract_info_for_stream", fake_stream)
    monkeypatch.setattr(server, "extract_youtube_info", fake_formats)
    assert client.get(f"/stream/{VIDEO}", headers=H).status_code == 200
    assert client.get(f"/formats/{VIDEO}", headers=H).status_code == 200
    assert calls == {"stream": 1, "formats": 0}


def test_formats_still_extracts_when_nothing_was_played(client, monkeypatch):
    calls = {"formats": 0}

    def fake_formats(video_id):
        calls["formats"] += 1
        return INFO, "android"

    monkeypatch.setattr(server, "extract_youtube_info", fake_formats)
    assert client.get(f"/formats/{VIDEO}", headers=H).status_code == 200
    assert calls["formats"] == 1


def test_a_stale_cache_entry_is_not_used(client, monkeypatch):
    server.remember_formats(VIDEO, {"video_formats": [], "audio_formats": []})
    with server._formats_cache_lock:
        server._formats_cache[VIDEO]["ts"] -= server.FORMATS_CACHE_TTL_SECONDS + 1

    monkeypatch.setattr(
        server, "extract_youtube_info", lambda video_id: (INFO, "android")
    )
    body = client.get(f"/formats/{VIDEO}", headers=H).json()
    assert body["video_formats"], "the fresh extraction is used"
