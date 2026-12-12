"""Cookies from the extension's own browser session, written for yt-dlp."""
import os
import stat

import pytest
from fastapi.testclient import TestClient

import server

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}

COOKIES = [
    {"name": "SID", "value": "abc123", "domain": ".youtube.com", "path": "/",
     "secure": True, "httpOnly": True, "hostOnly": False,
     "expirationDate": 4102444800},
    {"name": "PREF", "value": "tz=Africa.Cairo", "domain": ".youtube.com", "path": "/",
     "secure": True, "httpOnly": False, "hostOnly": False,
     "expirationDate": 4102444800},
    {"name": "local", "value": "x", "domain": "www.youtube.com", "path": "/",
     "secure": False, "httpOnly": False, "hostOnly": True, "expirationDate": None},
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    return tmp_path


@pytest.fixture
def client(env):
    return TestClient(server.app)


def test_a_browser_session_is_written_where_ytdlp_reads_it(env, client):
    res = client.post("/settings/session-cookies",
                      json={"site": "youtube.com", "cookies": COOKIES}, headers=AUTH)
    assert res.status_code == 200
    body = res.json()
    assert body["saved"] == 3
    assert body["signed_in"] is True

    path = server.session_cookies_path()
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Netscape HTTP Cookie File")
    assert "\tSID\tabc123" in text
    assert ".youtube.com\tTRUE\t/\tTRUE" in text
    assert "www.youtube.com\tFALSE\t/" in text


def test_the_file_is_private_to_this_user(env, client):
    client.post("/settings/session-cookies", json={"cookies": COOKIES}, headers=AUTH)
    mode = stat.S_IMODE(os.stat(server.session_cookies_path()).st_mode)
    assert mode == 0o600, f"cookie file mode is {oct(mode)}"


def test_ytdlp_itself_reads_the_written_file(env, client):
    """The real loader, not a mock: this is the contract that matters."""
    from yt_dlp.cookies import load_cookies

    body = client.post("/settings/session-cookies",
                       json={"cookies": COOKIES}, headers=AUTH).json()
    jar = load_cookies(str(server.session_cookies_path()), None, None)
    assert len(jar) == body["saved"]
    names = {cookie.name for cookie in jar}
    assert {"SID", "PREF", "local"} <= names


def test_the_engine_uses_it_for_downloads(env, client):
    client.post("/settings/session-cookies", json={"cookies": COOKIES}, headers=AUTH)
    opts = server.get_ydl_common_opts()
    assert opts["cookiefile"] == str(server.session_cookies_path())
    assert "cookiesfrombrowser" not in opts


def test_expired_cookies_are_dropped(env, client):
    stale = dict(COOKIES[0], name="OLD", expirationDate=1000)
    body = client.post("/settings/session-cookies",
                       json={"cookies": [stale, COOKIES[1]]}, headers=AUTH).json()
    assert body["saved"] == 1
    assert "OLD" not in server.session_cookies_path().read_text(encoding="utf-8")


def test_an_anonymous_session_is_reported_as_such(env, client):
    body = client.post("/settings/session-cookies",
                       json={"cookies": [COOKIES[1]]}, headers=AUTH).json()
    assert body["saved"] == 1
    assert body["signed_in"] is False
    assert client.get("/settings/session-cookies", headers=AUTH).json()["session_signed_in"] is False


def test_settings_report_the_session(env, client):
    client.post("/settings/session-cookies", json={"cookies": COOKIES}, headers=AUTH)
    body = client.get("/settings/session-cookies", headers=AUTH).json()
    assert body["session"] is True
    assert body["session_stale"] is False
    assert body["session_signed_in"] is True


def test_clearing_the_session_turns_it_off(env, client):
    client.post("/settings/session-cookies", json={"cookies": COOKIES}, headers=AUTH)
    res = client.post("/settings/session-cookies/clear", headers=AUTH)
    assert res.status_code == 200
    assert res.json()["session"] is False
    assert not server.session_cookies_path().exists()
    assert "cookiefile" not in server.get_ydl_common_opts()


def test_empty_or_useless_cookies_are_refused(env, client):
    assert client.post("/settings/session-cookies", json={"cookies": []},
                       headers=AUTH).status_code == 400
    useless = [{"name": "", "value": "x", "domain": ".youtube.com"}]
    assert client.post("/settings/session-cookies", json={"cookies": useless},
                       headers=AUTH).status_code == 400


def test_the_endpoint_requires_auth(env, client):
    assert client.post("/settings/session-cookies", json={"cookies": COOKIES}).status_code == 401


# ── where the file lives, and when it is refreshed ───────────────────────


def test_the_cookie_file_lives_in_the_state_folder_not_settings(env):
    """The reviewer's follow-up: it belongs under LOCALAPPDATA, not the
    roaming settings folder."""
    path = server.session_cookies_path()
    assert path.name == "session_cookies.txt"
    assert server.STATE_DIR in path.parents, "the file is under the state folder"
    assert server.SETTINGS_DIR not in path.parents, "and not under settings"


def test_an_old_cookie_file_is_moved_out_of_settings(env):
    old = server.SETTINGS_DIR / server.SESSION_COOKIES_FILE_NAME
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tkept\n", encoding="utf-8")

    server.migrate_session_cookies()

    assert not old.exists(), "the old file is gone from settings"
    new = server.session_cookies_path()
    assert new.is_file() and "kept" in new.read_text(encoding="utf-8")


def test_a_fresh_file_is_never_overwritten_by_a_stale_one(env):
    new = server.session_cookies_path()
    new.parent.mkdir(parents=True, exist_ok=True)
    new.write_text("# new\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tnew\n", encoding="utf-8")
    old = server.SETTINGS_DIR / server.SESSION_COOKIES_FILE_NAME
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("# old\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\told\n", encoding="utf-8")

    server.migrate_session_cookies()

    assert "new" in new.read_text(encoding="utf-8"), "the current file wins"
    assert old.exists(), "the old file is left where it was"


def test_the_engine_says_when_the_session_is_old_enough_to_refresh(env, monkeypatch):
    client = TestClient(server.app)
    client.post("/settings/session-cookies", json={"site": "youtube.com", "cookies": COOKIES}, headers=AUTH)
    fresh = client.get("/settings/session-cookies", headers=AUTH).json()
    assert fresh["session"] is True and fresh["session_stale"] is False

    # Pretend the file was written long ago.
    import time as _time

    later = _time.time() + server.SESSION_COOKIES_MAX_AGE_S + 5
    monkeypatch.setattr(server.time, "time", lambda: later)
    stale = client.get("/settings/session-cookies", headers=AUTH).json()
    assert stale["session_stale"] is True, "the popup only refreshes after this limit"
