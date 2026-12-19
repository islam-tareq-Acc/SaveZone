"""A finished broadcast is a normal video; a running one is a sentence.

He asked to play https://www.youtube.com/watch?v=-1GEnbXwPVI - a 57-minute
recording from a live channel - and got "engine answered 400 for /stream
(LIVE_STREAM)". The recording was finished, so it had to play like any other
video. Two things were wrong: one client's live-stream refusal ended the whole
extraction, and the engine believed the word "live" in a message instead of
asking yt-dlp what the video actually is.
"""
import copy

import pytest
from fastapi.testclient import TestClient

import server

H = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
VIDEO = "-1GEnbXwPVI"
LIVE_REFUSAL = "ERROR: [youtube] -1GEnbXwPVI: Live stream recording is not available"

PLAYABLE = {
    "title": "لا تخف إنني معكما أسمع وأرى",
    "uploader": "هيثم الدخين",
    "duration": 3454,
    "live_status": "was_live",
    "formats": [
        {
            "format_id": "251", "ext": "webm", "acodec": "opus", "vcodec": "none",
            "abr": 130, "url": "https://cdn.example/251", "protocol": "https",
            "http_headers": {},
        },
    ],
}

NO_AUDIO = {
    "title": "A broadcast",
    "duration": 600,
    "formats": [
        {"format_id": "sb0", "ext": "mhtml", "acodec": "none", "vcodec": "none"},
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


# ── the finished archive plays ───────────────────────────────────────────


def test_a_client_live_refusal_does_not_end_the_extraction(monkeypatch, client):
    """One client saying "live stream recording is not available" is not an answer.

    A different client serves the same archive, and this is exactly how a
    finished 57-minute recording was refused.
    """
    def behaviour(opts):
        if "extractor_args" in opts:
            raise RuntimeError(LIVE_REFUSAL)
        return copy.deepcopy(PLAYABLE)

    fake, calls = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)

    response = client.get(f"/stream/{VIDEO}", headers=H)

    assert response.status_code == 200, response.text
    assert response.json()["current_format_id"] == "251"
    assert len(calls) >= 2, "the next client was tried"


def test_a_finished_broadcast_is_never_reported_as_live(monkeypatch, client):
    """Every client refuses, but yt-dlp said this is a finished broadcast."""
    def behaviour(opts):
        if "extractor_args" in opts:
            raise RuntimeError(LIVE_REFUSAL)
        info = copy.deepcopy(NO_AUDIO)
        info["live_status"] = "was_live"
        return info

    fake, _ = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)
    monkeypatch.setattr(server, "downloader_behind", lambda: None)

    response = client.get(f"/stream/{VIDEO}", headers=H)

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "LIVE_STREAM" not in detail, f"a finished archive was refused as live: {detail}"
    assert detail.startswith("STREAM_NO_AUDIO"), detail


def test_a_running_broadcast_is_reported_as_live(monkeypatch, client):
    def behaviour(opts):
        info = copy.deepcopy(NO_AUDIO)
        info["live_status"] = "is_live"
        return info

    fake, _ = make_ydl(behaviour)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", fake)
    monkeypatch.setattr(server, "downloader_behind", lambda: None)

    response = client.get(f"/stream/{VIDEO}", headers=H)

    assert response.status_code == 400
    assert response.json()["detail"] == "LIVE_STREAM"


# ── the classifier asks, it does not guess ───────────────────────────────


def test_live_errors_are_retried_with_another_client():
    assert server._is_client_retryable_error(RuntimeError(LIVE_REFUSAL)) is True
    assert server._is_client_retryable_error(
        RuntimeError("This live event will begin in 2 hours")
    ) is True


def test_the_live_words_still_classify():
    assert server.classify_engine_error("This live event will begin in 2 hours") == "LIVE_STREAM"
    assert server.classify_engine_error(LIVE_REFUSAL) == "LIVE_STREAM"
    assert server.classify_engine_error("Premieres in 3 hours") == "LIVE_STREAM"


def test_a_plain_failure_is_not_live():
    assert server.classify_engine_error("ERROR: [youtube] abc: Video unavailable") is None
    assert server.classify_engine_error("Requested format is not available") is None


def test_a_known_finished_video_overrides_the_word_live():
    """yt-dlp said "live" in one line and "was_live" in another: the status wins."""
    code = server.stream_no_audio_code(
        formats=[], last_error=RuntimeError(LIVE_REFUSAL), live_status="was_live"
    )
    assert code != "LIVE_STREAM"
    code = server.stream_no_audio_code(
        formats=[], last_error=RuntimeError(LIVE_REFUSAL), live_status="is_live"
    )
    assert code == "LIVE_STREAM"
    # Nothing known about the video: keep the word yt-dlp used.
    code = server.stream_no_audio_code(
        formats=[], last_error=RuntimeError(LIVE_REFUSAL), live_status=None
    )
    assert code == "LIVE_STREAM"


def test_the_refusal_is_a_sentence_the_page_can_show():
    """LIVE_STREAM is one of the codes the overlay and the popup have words for."""
    from pathlib import Path

    content = Path(__file__).resolve().parent.parent.joinpath("src", "extension", "content.js").read_text(encoding="utf-8")
    popup = Path(__file__).resolve().parent.parent.joinpath("src", "extension", "popup.js").read_text(encoding="utf-8")
    i18n = Path(__file__).resolve().parent.parent.joinpath("src", "extension", "i18n.js").read_text(encoding="utf-8")
    assert "LIVE_STREAM: {" in content, "the overlay has words for a live broadcast"
    assert "This build cannot save a broadcast while it is running" in content
    assert "case 'LIVE_STREAM'" in popup, "the popup download path has words for it"
    assert "err_live_stream" in i18n and "can only be captured while it is running" not in i18n


# ── no engine code may reach a screen without words ──────────────────────
#
# The 400 that started this was rendered as a code. Every code the engine can
# send has to have a sentence in the player card and in the popup, or the next
# one will be just as opaque.


def _engine_codes():
    import re
    from pathlib import Path

    source = Path(server.__file__).read_text(encoding="utf-8")
    return set(re.findall(r'^([A-Z][A-Z_]{3,}) = "\1"$', source, re.MULTILINE))


def test_the_code_list_is_not_empty():
    assert len(_engine_codes()) >= 10


def test_every_engine_code_has_words_in_the_overlay():
    from pathlib import Path

    content = Path(__file__).resolve().parent.parent.joinpath("src", "extension", "content.js").read_text(encoding="utf-8")
    missing = [code for code in sorted(_engine_codes()) if f"{code}: {{" not in content]
    assert not missing, f"codes with no words in the player card: {missing}"


def test_every_engine_code_has_words_in_the_popup():
    from pathlib import Path

    popup = Path(__file__).resolve().parent.parent.joinpath("src", "extension", "popup.js").read_text(encoding="utf-8")
    missing = [code for code in sorted(_engine_codes()) if f"case '{code}'" not in popup]
    assert not missing, f"codes with no words in the popup: {missing}"


def test_the_console_line_carries_the_sentence_too():
    from pathlib import Path

    content = Path(__file__).resolve().parent.parent.joinpath("src", "extension", "content.js").read_text(encoding="utf-8")
    assert "ENGINE_FAILURE_TEXT[failureCode].title" in content, (
        "the logged line must end in the same words as the card"
    )
