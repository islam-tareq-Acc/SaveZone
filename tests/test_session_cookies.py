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


# ── a refused site is downloaded with no cookies at all ──────────────────


def test_a_refused_site_gets_no_cookiefile_even_when_one_is_saved(env, client):
    """The reviewer's point: a refusal must not quietly fall back to the
    session already on disk."""
    client.post("/settings/session-cookies", json={"cookies": COOKIES}, headers=AUTH)
    assert server.get_ydl_common_opts()["cookiefile"] == str(server.session_cookies_path())

    refused = server.get_ydl_common_opts(use_session_cookies=False)
    assert "cookiefile" not in refused, "a refused run loads no cookie file at all"
    assert "cookiesfrombrowser" not in refused


def test_the_link_format_listing_honours_the_cookie_flag(env, client, monkeypatch):
    seen = {}

    def fake_extract(url, use_session_cookies=True):
        seen["use_session_cookies"] = use_session_cookies
        return {"title": "clip", "formats": [{"format_id": "mp4", "ext": "mp4"}]}

    monkeypatch.setattr(server, "extract_link_info", fake_extract)
    monkeypatch.setattr(server, "ensure_link_allowed", lambda url: None)
    monkeypatch.setattr(server, "resolve_link_url", lambda url: url)
    monkeypatch.setattr(server, "is_adult_result", lambda info: False)

    client.get("/link/formats?url=https://example.com/a.mp4&cookies=0", headers=AUTH)
    assert seen["use_session_cookies"] is False
    client.get("/link/formats?url=https://example.com/a.mp4", headers=AUTH)
    assert seen["use_session_cookies"] is True, "the default is unchanged"


def test_the_link_download_honours_the_cookie_flag(env, client, monkeypatch):
    seen = {}

    def fake_run(dl_id, key, format_id, safe_filename, output_dir=None,
                 source_url=None, use_session_cookies=True):
        seen["use_session_cookies"] = use_session_cookies
        return "finished"

    monkeypatch.setattr(server, "run_single_download", fake_run)
    monkeypatch.setattr(server, "ensure_link_allowed", lambda url: None)
    monkeypatch.setattr(server, "resolve_link_url", lambda url: url)

    res = client.get("/link/start?url=https://example.com/a.mp4&format_id=mp4&cookies=0", headers=AUTH)
    assert res.status_code == 200
    for _ in range(50):
        if "use_session_cookies" in seen:
            break
        import time as _time
        _time.sleep(0.02)
    assert seen["use_session_cookies"] is False


# ── the popup names the site the session belongs to ──────────────────────


def test_the_settings_report_which_site_the_session_belongs_to(env, client):
    client.post("/settings/session-cookies",
                json={"site": "vimeo.com",
                      "cookies": [dict(COOKIES[1], name="vimeo_session",
                                       domain=".vimeo.com")]}, headers=AUTH)
    body = client.get("/settings/session-cookies", headers=AUTH).json()
    assert body["session"] is True
    assert body["session_signed_in"] is False, "a non-YouTube session is not a YouTube sign-in"
    assert body["session_site"] == "vimeo.com"
    assert [s["site"] for s in body["session_sites"]] == ["vimeo.com"]
    assert body["session_count"] == 1


def test_the_session_sites_list_what_the_file_really_holds(env, client):
    client.post("/settings/session-cookies", json={"cookies": COOKIES}, headers=AUTH)
    client.post("/settings/session-cookies",
                json={"site": "vimeo.com",
                      "cookies": [dict(COOKIES[1], name="vimeo_session",
                                       domain=".vimeo.com")]}, headers=AUTH)
    body = client.get("/settings/session-cookies", headers=AUTH).json()
    sites = {s["site"]: s["cookies"] for s in body["session_sites"]}
    youtube_lines = sum(n for site, n in sites.items() if site.endswith("youtube.com"))
    assert youtube_lines == 3, "the earlier site's cookies are still in the file"
    assert sites.get("vimeo.com") == 1
    assert body["session_site"] == "vimeo.com", "the last site written is reported as such"


def test_clearing_the_session_reports_no_sites(env, client):
    client.post("/settings/session-cookies", json={"cookies": COOKIES}, headers=AUTH)
    client.post("/settings/session-cookies/clear", headers=AUTH)
    body = client.get("/settings/session-cookies", headers=AUTH).json()
    assert body["session"] is False
    assert body["session_site"] == ""
    assert body["session_sites"] == []


# ── a pasted playlist link is a batch, and keeps the cookie decision ─────


def _fake_playlist(monkeypatch, entries, title="A playlist"):
    calls = {}

    def fake_entries(url, use_session_cookies=True):
        calls["url"] = url
        calls["use_session_cookies"] = use_session_cookies
        return (title, entries)

    monkeypatch.setattr(server, "extract_link_playlist_entries", fake_entries)
    monkeypatch.setattr(server, "ensure_link_allowed", lambda url: None)
    monkeypatch.setattr(server, "resolve_link_url", lambda url: url)
    return calls


def test_a_pasted_playlist_link_lists_its_entries(env, client, monkeypatch):
    entries = [
        {"url": "https://example.com/1.mp4", "video_id": "1", "title": "One", "duration": 5},
        {"url": "https://example.com/2.mp4", "video_id": "2", "title": "Two", "duration": 6},
    ]
    _fake_playlist(monkeypatch, entries)

    def fake_extract(url, use_session_cookies=True):
        if url.endswith("/list"):
            return {"_type": "playlist", "title": "A playlist",
                    "entries": [{"url": "https://example.com/1.mp4"}]}
        return {"title": "One", "formats": [{
            "format_id": "mp4", "ext": "mp4", "url": "https://example.com/1.mp4",
            "vcodec": "h264", "acodec": "aac", "protocol": "https",
            "width": 640, "height": 360, "tbr": 500,
        }]}

    monkeypatch.setattr(server, "extract_link_info", fake_extract)
    monkeypatch.setattr(server, "is_adult_result", lambda info: False)

    res = client.get("/link/formats?url=https://example.com/list&cookies=0", headers=AUTH)
    assert res.status_code == 200
    body = res.json()
    assert body["type"] == "playlist", "a playlist link is reported as a playlist, not refused"
    assert body["count"] == 2
    assert [e["url"] for e in body["entries"]] == ["https://example.com/1.mp4", "https://example.com/2.mp4"]
    assert body["video_formats"], "the first entry's formats are offered for the quality picker"


def test_a_pasted_playlist_batch_keeps_the_cookie_decision(env, client, monkeypatch):
    entries = [
        {"url": "https://example.com/1.mp4", "video_id": "1", "title": "One", "duration": 5},
        {"url": "https://example.com/2.mp4", "video_id": "2", "title": "Two", "duration": 6},
    ]
    calls = _fake_playlist(monkeypatch, entries)
    seen = []

    def fake_run(dl_id, video_id, format_id, safe_filename, output_dir=None,
                 source_url=None, use_session_cookies=True):
        seen.append((source_url, use_session_cookies))
        return "finished"

    monkeypatch.setattr(server, "run_single_download", fake_run)

    res = client.post("/link/playlist/start",
                      json={"url": "https://example.com/list-cookies", "kind": "video",
                            "format_id": "best", "cookies": 0}, headers=AUTH)
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 2
    assert calls["use_session_cookies"] is False, "the batch resolves entries without cookies too"

    for _ in range(100):
        if len(seen) >= 2:
            break
        import time as _time
        _time.sleep(0.02)
    assert len(seen) == 2, "both entries were attempted"
    assert all(url and url.startswith("https://example.com/") for url, _ in seen)
    assert all(use is False for _, use in seen), "no entry falls back to the saved session"


def test_a_pasted_playlist_takes_a_range(env, client, monkeypatch):
    entries = [{"url": f"https://example.com/{i}.mp4", "video_id": str(i),
                "title": f"Item {i}", "duration": 5} for i in range(1, 6)]
    _fake_playlist(monkeypatch, entries)
    monkeypatch.setattr(server, "run_single_download",
                        lambda *a, **k: "finished")

    res = client.post("/link/playlist/start",
                      json={"url": "https://example.com/list-range", "kind": "audio",
                            "start": 2, "end": 3}, headers=AUTH)
    assert res.status_code == 200
    assert res.json()["total"] == 2
    with server._batches_lock:
        batch = server.PLAYLIST_BATCHES[res.json()["batch_id"]]
    assert [e["source_url"] for e in batch["entries"]] == [
        "https://example.com/2.mp4", "https://example.com/3.mp4"
    ]


def test_one_failing_entry_does_not_stop_the_batch(env, client, monkeypatch):
    entries = [{"url": f"https://example.com/{i}.mp4", "video_id": str(i),
                "title": f"Item {i}", "duration": 5} for i in range(1, 4)]
    _fake_playlist(monkeypatch, entries)

    def flaky(dl_id, video_id, format_id, safe_filename, output_dir=None,
              source_url=None, use_session_cookies=True):
        if video_id == "2":
            with server._downloads_lock:
                server.ACTIVE_DOWNLOADS.setdefault(dl_id, {})["error"] = "gone"
            return "error"
        return "finished"

    monkeypatch.setattr(server, "run_single_download", flaky)

    res = client.post("/link/playlist/start",
                      json={"url": "https://example.com/list-failure", "kind": "video"}, headers=AUTH)
    batch_id = res.json()["batch_id"]
    for _ in range(200):
        with server._batches_lock:
            batch = server.PLAYLIST_BATCHES.get(batch_id)
            if batch and batch["state"] == "finished":
                break
        import time as _time
        _time.sleep(0.02)

    statuses = [e["status"] for e in batch["entries"]]
    assert statuses == ["done", "error", "done"], f"one failure must not stop the rest: {statuses}"
    assert batch["entries"][1]["error"] == "gone", "the failure is reported on its own entry"
    assert batch["stats"] == {"done": 2, "failed": 1, "total": 3}


# ── /stream never answers 400 without a code ─────────────────────────────


def test_stream_rejects_a_bad_video_id_with_a_code(env, client):
    res = client.get("/stream/not-a-video-id", headers=AUTH)
    assert res.status_code == 400
    assert res.json()["detail"] == "INVALID_VIDEO_ID", "the page renders codes, not sentences"


def test_stream_says_when_nothing_is_playable(env, client, monkeypatch):
    def boom(video_id):
        raise server.NoPlayableAudioError(video_id, attempts=[], last_error=None)

    monkeypatch.setattr(server, "_extract_info_for_stream", boom)
    monkeypatch.setattr(server, "downloader_behind", lambda: None)
    res = client.get("/stream/aqz-KE-bpKQ", headers=AUTH)
    assert res.status_code == 400
    assert res.json()["detail"] == "STREAM_NO_AUDIO"


def test_stream_blames_the_downloader_when_an_update_is_waiting(env, client, monkeypatch):
    """His footer case: the update is installed, the running engine is old."""
    def boom(video_id):
        raise server.NoPlayableAudioError(video_id, attempts=[], last_error=None)

    monkeypatch.setattr(server, "_extract_info_for_stream", boom)
    monkeypatch.setattr(
        server, "downloader_behind",
        lambda: "a newer downloader is installed and the engine has not restarted",
    )
    res = client.get("/stream/aqz-KE-bpKQ", headers=AUTH)
    assert res.status_code == 400
    assert res.json()["detail"] == "STREAM_NO_AUDIO_DOWNLOADER"


def test_stream_keeps_its_reason_codes(env, client, monkeypatch):
    def bot(video_id):
        raise RuntimeError("Sign in to confirm you're not a bot")

    monkeypatch.setattr(server, "_extract_info_for_stream", bot)
    res = client.get("/stream/aqz-KE-bpKQ", headers=AUTH)
    assert res.status_code == 400
    assert res.json()["detail"] == "SIGN_IN_REQUIRED", "a known reason keeps its code"


def test_stream_never_answers_with_a_bare_sentence(env, client, monkeypatch):
    def weird(video_id):
        raise RuntimeError("something odd happened in a very specific way")

    monkeypatch.setattr(server, "_extract_info_for_stream", weird)
    res = client.get("/stream/aqz-KE-bpKQ", headers=AUTH)
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert detail.startswith("STREAM_FAILED"), f"an unclassifiable failure still carries a code, got {detail!r}"
    assert "very specific way" in detail, "and the sentence is kept for the page's retry and wording"


# ── an audio request never saves a video ────────────────────────────────


def test_an_audio_batch_never_falls_back_to_a_video_file():
    selector = server.batch_format_selector("audio", None)
    assert "bestaudio" in selector
    assert "/best" not in selector.replace("bestaudio", ""), (
        f"an audio batch must not fall back to a complete video: {selector!r}"
    )


def test_a_bestaudio_request_stays_audio_only():
    source = open(server.__file__, encoding="utf-8").read()
    assert 'format_id = "bestaudio[ext=m4a]/bestaudio"' in source
    assert '"bestaudio[ext=m4a]/bestaudio/best"' not in source
