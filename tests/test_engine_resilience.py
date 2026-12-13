"""The engine must not depend on one upstream shape, must not leak, and must
say what went wrong.

Each test here pins one way the 1.9.13 failure class could come back: a retry
that hides the real error, a cache that grows for the life of the process, a
download selector with no last resort, and a downloader so old that YouTube
breaks it silently.
"""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import server


@pytest.fixture
def client():
    return TestClient(server.app)


def make_ydl(behaviour):
    calls = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = dict(opts)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=False):
            calls.append(url)
            return behaviour(self.opts, len(calls))

    return FakeYDL, calls


# ── retries only where a retry can help ──────────────────────────────────

def test_a_dead_link_is_not_retried(monkeypatch):
    """Asking twice cannot un-delete a video; it only doubles the wait."""
    def behaviour(opts, n):
        raise RuntimeError("ERROR: [youtube] X: This video is unavailable")

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)

    with pytest.raises(RuntimeError):
        server.extract_link_info("https://www.youtube.com/watch?v=X")
    assert len(calls) == 1


def test_a_rate_limit_is_retried_once(monkeypatch):
    def behaviour(opts, n):
        if n == 1:
            raise RuntimeError("ERROR: HTTP Error 503: Service Unavailable")
        return {"title": "ok"}

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)

    assert server.extract_link_info("https://example.com/x")["title"] == "ok"
    assert len(calls) == 2


def test_the_first_real_error_is_the_one_reported(monkeypatch):
    """A permanent failure after a transient one must not be masked."""
    def behaviour(opts, n):
        if n == 1:
            raise RuntimeError("ERROR: Connection reset by peer")
        raise RuntimeError("ERROR: [youtube] X: Private video")

    fake, _ = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)

    with pytest.raises(RuntimeError) as caught:
        server.extract_link_info("https://example.com/x")
    assert "Private video" in str(caught.value)


def test_transient_classification():
    assert server.is_transient_extract_error(RuntimeError("HTTP Error 429: Too Many Requests"))
    assert server.is_transient_extract_error(RuntimeError("ERROR: Connection reset by peer"))
    assert not server.is_transient_extract_error(RuntimeError("ERROR: [youtube] X: This video is unavailable"))
    assert not server.is_transient_extract_error(RuntimeError("ERROR: Unsupported URL: https://x"))
    assert not server.is_transient_extract_error(RuntimeError("Sign in to confirm you're not a bot"))


# ── caches stay bounded ──────────────────────────────────────────────────

def test_stream_cache_is_bounded_and_expires():
    cache = {}
    now = 1_000_000.0
    for index in range(200):
        cache[f"video{index}:default"] = {"expires": now + 60}
        server._prune_expired(cache, now, 0, "expires", server.STREAM_CACHE_MAX_ENTRIES)
    assert len(cache) <= server.STREAM_CACHE_MAX_ENTRIES

    server._prune_expired(cache, now + 61, 0, "expires", server.STREAM_CACHE_MAX_ENTRIES)
    assert cache == {}


def test_playlist_cache_expires():
    cache = {"PL123": {"payload": {"count": 3}, "ts": 1_000_000.0}}
    server._prune_expired(
        cache,
        1_000_000.0 + server.PLAYLIST_INFO_TTL_SECONDS + 1,
        server.PLAYLIST_INFO_TTL_SECONDS,
        "ts",
        server.PLAYLIST_CACHE_MAX_ENTRIES,
    )
    assert cache == {}


# ── download selectors keep a last resort ────────────────────────────────

def test_batch_audio_selector_stays_audio_only():
    selector = server.batch_format_selector("audio", None)
    assert selector.startswith("bestaudio[ext=m4a]/bestaudio")
    assert "/best" not in selector.replace("bestaudio", ""), (
        "an audio batch must fail honestly rather than save a video file"
    )
    assert "bestvideo+bestaudio" in server.batch_format_selector("video", None)
    # An explicit pick is tried first, but the batch must survive the entries
    # that do not carry it, so the audio-only chain follows it. (This used to
    # assert the id was used alone, which is exactly what broke a batch whose
    # first video had a format the others did not.)
    picked = server.batch_format_selector("audio", "251")
    assert picked.startswith("251/"), picked
    assert "/best" not in picked.replace("bestaudio", ""), (
        "the fallback behind a picked audio format stays audio-only"
    )


# ── a stale downloader is reported, not hidden ──────────────────────────

def test_age_of_the_installed_downloader():
    today = date.today()
    assert server.ytdlp_age_days(f"{today.year}.{today.month}.{today.day}") == 0
    old = today - timedelta(days=server.YTDLP_STALE_AFTER_DAYS + 10)
    assert server.ytdlp_age_days(f"{old.year}.{old.month}.{old.day}") > server.YTDLP_STALE_AFTER_DAYS
    assert server.ytdlp_age_days("unknown") is None
    assert server.ytdlp_age_days("dev-build") is None


def test_ping_flags_a_stale_downloader(monkeypatch, client):
    monkeypatch.setattr(server.yt_dlp.version, "__version__", "2020.1.1", raising=False)
    body = client.get("/ping").json()
    assert body["ytdlp_age_days"] > server.YTDLP_STALE_AFTER_DAYS
    assert body["ytdlp_stale"] is True


def test_ping_does_not_flag_a_current_downloader(monkeypatch, client):
    today = date.today()
    monkeypatch.setattr(
        server.yt_dlp.version, "__version__", f"{today.year}.{today.month}.{today.day}", raising=False
    )
    body = client.get("/ping").json()
    assert body["ytdlp_age_days"] == 0
    assert body["ytdlp_stale"] is False


def test_ping_stops_nagging_when_nothing_newer_can_be_installed(monkeypatch, client):
    """On a Python the newest release does not support, age alone is not a fault."""
    monkeypatch.setattr(server.yt_dlp.version, "__version__", "2020.1.1", raising=False)
    monkeypatch.setattr(
        server.engine_updates, "state_summary",
        lambda: {"installed": "2020.1.1", "latest": "2020.1.1", "pending_restart": False, "last_result": "up-to-date"},
    )
    body = client.get("/ping").json()
    assert body["ytdlp_age_days"] > server.YTDLP_STALE_AFTER_DAYS
    assert body["ytdlp_stale"] is False
