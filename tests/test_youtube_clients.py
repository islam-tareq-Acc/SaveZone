"""YouTube extraction walks a chain of token-free clients, not one client."""
import pytest
from fastapi.testclient import TestClient

import server

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}

BOT_CHECK = (
    "ERROR: [youtube] x: Sign in to confirm you're not a bot. "
    "Use --cookies-from-browser or --cookies for the authentication."
)


@pytest.fixture(autouse=True)
def no_saved_session(monkeypatch):
    """These tests are about the client chain, not about cookies."""
    monkeypatch.setattr(server, "session_cookies_present", lambda: False)


def fake_ydl(monkeypatch, results):
    """results: client name (or None for default) -> 'ok' | 'bot' | 'other'."""
    calls = []

    class FakeYDL:
        def __init__(self, opts=None, **kwargs):
            self.opts = opts or {}
            args = (self.opts.get("extractor_args") or {}).get("youtube") or {}
            client = (args.get("player_client") or [None])[0]
            self.client = client
            calls.append(client)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=False):
            outcome = results.get(self.client, "bot")
            if outcome == "ok":
                return {"id": "x", "title": "T", "formats": [
                    {"format_id": "1", "url": "https://x/1.mp4", "ext": "mp4",
                     "vcodec": "h264", "acodec": "mp4a", "height": 360}]}
            if outcome == "other":
                raise RuntimeError("ERROR: [youtube] x: Video unavailable")
            raise RuntimeError(BOT_CHECK)

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    return calls


def test_the_chain_is_made_of_clients_that_need_no_po_token():
    chain = [c for c in server.YOUTUBE_CLIENT_CHAIN if c]
    # Per yt-dlp's PO Token Guide: these need a token for GVS or Player.
    for needs_token in ("mweb", "web", "android", "ios", "web_music", "tv_simply"):
        assert needs_token not in chain, f"{needs_token} needs a PO Token"


def test_a_blocked_default_client_falls_through_to_the_next(monkeypatch):
    calls = fake_ydl(monkeypatch, {None: "bot", "android_vr": "ok"})
    info, client = server.extract_youtube_info("abc12345678")
    assert client == "android_vr"
    assert info["formats"]
    assert calls[:2] == [None, "android_vr"]


def test_a_working_client_is_not_remembered_for_the_next_video(monkeypatch):
    """One video's winner used to steer every later video, and every tab."""
    fake_ydl(monkeypatch, {None: "bot", "android_vr": "ok"})
    server.extract_youtube_info("abc12345678")
    calls = fake_ydl(monkeypatch, {"android_vr": "ok", None: "bot"})
    server.extract_youtube_info("abc12345678")
    assert calls[0] is None, "the chain must start at the same place every time"


def test_when_every_client_fails_the_first_error_is_raised(monkeypatch):
    calls = fake_ydl(monkeypatch, {})
    with pytest.raises(RuntimeError) as exc:
        server.extract_youtube_info("abc12345678")
    assert "not a bot" in str(exc.value)
    assert len(calls) == len(server.YOUTUBE_CLIENT_CHAIN), "every client was tried"


def test_formats_endpoint_reports_the_bot_check_as_a_code(monkeypatch):
    fake_ydl(monkeypatch, {})
    server.session_cookies_path().unlink(missing_ok=True)
    res = TestClient(server.app).get("/formats/abc12345678", headers=AUTH)
    assert res.status_code == 400
    assert res.json()["detail"] == server.SIGN_IN_REQUIRED


def test_an_expired_session_is_named_as_such_not_as_signed_out(monkeypatch):
    """A cookie file that is no longer accepted is not the same problem as a
    browser that was never signed in, and the fix differs: refresh, not sign in."""
    fake_ydl(monkeypatch, {})
    # This one is about the cookie file itself, so the autouse "no saved
    # session" stub must not apply.
    monkeypatch.setattr(server, "session_cookies_present", lambda: True)
    path = server.session_cookies_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    res = TestClient(server.app).get("/formats/abc12345678", headers=AUTH)
    assert res.status_code == 400
    assert res.json()["detail"] == server.SESSION_EXPIRED
    path.unlink(missing_ok=True)
