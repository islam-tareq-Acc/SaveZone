"""No raw extractor line reaches the popup: codes and cleaned sentences only."""
import pytest
from fastapi.testclient import TestClient

import server

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}

BOT_CHECK = (
    "ERROR: [youtube] hj0AH7HUge8: Sign in to confirm you're not a bot. "
    "Use --cookies-from-browser or --cookies for the authentication. "
    "See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp  "
    "for how to manually pass cookies. Also see  "
    "https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies  "
    "for tips on effectively exporting YouTube cookies"
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    return tmp_path


def test_the_bot_check_becomes_a_code_on_the_youtube_path(env):
    """This is the YouTube path, not the link path, and it used to echo."""
    assert server.classify_engine_error(BOT_CHECK) == server.SIGN_IN_REQUIRED
    assert server.public_download_error(RuntimeError(BOT_CHECK)) == server.SIGN_IN_REQUIRED


def test_the_bot_check_is_a_code_on_the_link_path_too(env):
    assert server.public_download_error(RuntimeError(BOT_CHECK)) == server.SIGN_IN_REQUIRED


def test_formats_endpoint_answers_with_the_code(env, monkeypatch):
    def boom(url, **kwargs):
        raise RuntimeError(BOT_CHECK)

    class FakeYDL:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, *a, **k):
            raise RuntimeError(BOT_CHECK)

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    res = TestClient(server.app).get("/formats/hj0AH7HUge8", headers=AUTH)
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert detail == server.SIGN_IN_REQUIRED
    assert "github.com" not in detail and "--cookies" not in detail


def test_clean_text_drops_flags_links_and_prefixes(env):
    cleaned = server.clean_engine_text(
        "ERROR: [youtube] abc123: Video unavailable. See https://example.com/x for more"
    )
    assert cleaned == "Video unavailable"


def test_clean_text_refuses_to_pass_internals_through(env):
    assert server.clean_engine_text("Use --cookies-from-browser please") == (
        server.UNKNOWN_ERROR
    )
    assert server.clean_engine_text("Traceback (most recent call last): ...") == (
        server.UNKNOWN_ERROR
    )
    assert server.clean_engine_text("") == server.UNKNOWN_ERROR


def test_known_failures_still_get_their_plain_sentence(env):
    assert server.public_download_error(
        RuntimeError("ERROR: [youtube] x: Video unavailable")
    ) == "This video is unavailable."
    assert server.public_download_error(
        RuntimeError("ERROR: [youtube] x: This video is not available in your country")
    ) == "This video is not available in your region."


def test_a_cleaned_extractor_line_keeps_no_url(env):
    out = server.public_download_error(
        RuntimeError("ERROR: [vimeo] 1: Something odd happened at https://vimeo.com/x")
    )
    assert "http" not in out
    assert out.startswith("Something odd happened")


def test_link_formats_cleans_an_unclassified_failure(env, monkeypatch):
    def boom(url, **kwargs):
        raise RuntimeError(
            "ERROR: [vimeo] 1: Odd failure at https://vimeo.com/x. See https://example.com"
        )

    monkeypatch.setattr(server, "extract_link_info", boom)
    res = TestClient(server.app).get(
        "/link/formats", params={"url": "https://vimeo.com/1"}, headers=AUTH
    )
    detail = res.json()["detail"]
    assert "http" not in detail
    assert "[" not in detail
