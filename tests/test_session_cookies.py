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
