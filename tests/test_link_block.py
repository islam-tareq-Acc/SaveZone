"""Adult-site block on the any-link downloader (/link/formats, /link/start).

The block lives in the engine, so the popup cannot skip it. Two layers are
covered here: the URL itself (domains, host keywords, subdomains, redirects)
and what yt-dlp reports about the media (age_limit / adult extractor).
"""
import re
from pathlib import Path

import pytest
import yt_dlp
from fastapi.testclient import TestClient

import server

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}

GOOD_INFO = {
    "id": "abc",
    "title": "Example Clip",
    "ext": "wav",
    "extractor_key": "FakeClips",
    "duration": 3,
    "formats": [
        {"format_id": "main", "url": "http://127.0.0.1:1/m.wav", "ext": "wav",
         "protocol": "http", "vcodec": "none", "acodec": "wav", "abr": 128},
    ],
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    return tmp_path


# ---- layer 1: the URL -------------------------------------------------------

ADULT_URLS = [
    "https://www.pornhub.com/view_video.php?viewkey=abc",
    "https://pornhub.com/view_video.php?viewkey=abc",
    "https://de.xhamster.com/videos/x-123",
    "https://xhamster.desi/videos/x-123",
    "https://xhday.com/videos/x-123",
    "https://www.xvideos.com/video123/x",
    "https://www.xnxx.com/video-123/x",
    "https://www.redtube.com/123",
    "https://www.youporn.com/watch/123",
    "https://spankbang.com/abc/video/x",
    "https://www.sexu.com/video/1",
    "https://sex.com/video/1",
    "https://www.onlyfans.com/someone",
    "https://chaturbate.com/someone",
    "https://xxx.com/video/1",
    "https://cam4.com/someone",
]

CLEAN_URLS = [
    "https://clips.example.com/watch/abc",
    "https://www.youtube.com/watch?v=abc",
    "https://vimeo.com/12345",
    "https://www.adultswim.com/videos/rick-and-morty",
    "https://www.paramountpressexpress.com/show/",
    "https://www.sussex.ac.uk/news",
    "https://essex.gov.uk/services",
    "https://www.radiotimes.com/tv/",
]


def test_adult_urls_are_blocked():
    for url in ADULT_URLS:
        assert server.is_adult_url(url) is True, url


def test_clean_urls_pass():
    for url in CLEAN_URLS:
        assert server.is_adult_url(url) is False, url


def test_subdomains_and_mirrors_match():
    assert server.is_adult_url("https://a.b.c.pornhub.com/x")
    assert server.is_adult_url("https://m.nuvid.com/x")
    assert server.is_adult_url("https://xhms.pro/x")
    assert server.is_adult_url("https://txxx.tube/x")


def test_innocent_hosts_that_contain_a_token_are_not_blocked():
    """Whole labels only: a brand token inside a longer label is not a match."""
    for url in ["https://xxxl.com/", "https://cam4you.com/"]:
        assert server.is_adult_url(url) is False, url


def test_path_and_query_do_not_block():
    # Only the host is judged: a clean site is not blocked for a word in the path.
    assert server.is_adult_url("https://example.com/watch/porn-compilation") is False


# ---- layer 2: what yt-dlp reports ------------------------------------------


def test_age_limit_info_is_adult():
    assert server.is_adult_info({"age_limit": 18}) is True
    assert server.is_adult_info({"age_limit": "18"}) is True
    assert server.is_adult_info({"age_limit": 0}) is False
    assert server.is_adult_info({}) is False
    assert server.is_adult_info(None) is False


def test_adult_extractor_info_is_adult():
    assert server.is_adult_info({"extractor_key": "PornHub"}) is True
    assert server.is_adult_info({"extractor_key": "xhamster"}) is True
    assert server.is_adult_info({"extractor_key": "Youtube"}) is False


def test_playlist_entries_are_checked():
    info = {"_type": "playlist", "entries": [{"age_limit": 0}, {"age_limit": 18}]}
    assert server.is_adult_info(info) is True


def test_match_filter_refuses_adult_media():
    with pytest.raises(Exception) as exc:
        server.adult_match_filter({"age_limit": 18})
    assert server.ADULT_BLOCKED in str(exc.value)
    assert server.adult_match_filter({"age_limit": 0}) is None


# ---- the endpoints ---------------------------------------------------------


def test_link_formats_blocks_adult_url_before_extraction(env, monkeypatch):
    called = []
    monkeypatch.setattr(server, "extract_link_info", lambda url, **kwargs: called.append(url) or GOOD_INFO)
    with TestClient(server.app) as c:
        r = c.get("/link/formats",
                  params={"url": "https://www.pornhub.com/view_video.php?viewkey=abc"},
                  headers=AUTH)
    assert r.status_code == 403
    assert r.json()["detail"] == server.ADULT_BLOCKED
    assert called == []


def test_link_formats_blocks_subdomain(env, monkeypatch):
    monkeypatch.setattr(server, "extract_link_info", lambda url, **kwargs: GOOD_INFO)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://de.xhamster.com/videos/x-1"}, headers=AUTH)
    assert r.status_code == 403


def test_link_formats_blocks_after_redirect(env, monkeypatch):
    """A shortener that lands on an adult site is caught after resolve_link_url."""
    monkeypatch.setattr(server, "resolve_link_url",
                        lambda url, **kwargs: "https://www.pornhub.com/view_video.php?viewkey=abc")
    called = []
    monkeypatch.setattr(server, "extract_link_info", lambda url, **kwargs: called.append(url) or GOOD_INFO)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://bit.ly/abc"}, headers=AUTH)
    assert r.status_code == 403
    assert called == []


def test_link_formats_blocks_age_limited_media(env, monkeypatch):
    """Clean-looking host, but yt-dlp says the media is adult."""
    monkeypatch.setattr(server, "resolve_link_url", lambda url, **kwargs: url)
    monkeypatch.setattr(server, "extract_link_info",
                        lambda url, **kwargs: dict(GOOD_INFO, age_limit=18))
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=AUTH)
    assert r.status_code == 403
    assert r.json()["detail"] == server.ADULT_BLOCKED


def test_link_formats_blocks_adult_extractor(env, monkeypatch):
    monkeypatch.setattr(server, "resolve_link_url", lambda url, **kwargs: url)
    monkeypatch.setattr(server, "extract_link_info",
                        lambda url, **kwargs: dict(GOOD_INFO, extractor_key="PornHub"))
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=AUTH)
    assert r.status_code == 403


def test_link_start_blocks_adult_url(env, monkeypatch):
    started = []
    monkeypatch.setattr(server, "run_single_download", lambda *a, **k: started.append(a))
    with TestClient(server.app) as c:
        r = c.get("/link/start",
                  params={"url": "https://www.xvideos.com/video123/x", "filename": "x.mp4"},
                  headers=AUTH)
    assert r.status_code == 403
    assert r.json()["detail"] == server.ADULT_BLOCKED
    assert started == []


def test_link_start_blocks_after_redirect(env, monkeypatch):
    monkeypatch.setattr(server, "resolve_link_url",
                        lambda url, **kwargs: "https://www.xnxx.com/video-123/x")
    started = []
    monkeypatch.setattr(server, "run_single_download", lambda *a, **k: started.append(a))
    with TestClient(server.app) as c:
        r = c.get("/link/start", params={"url": "https://t.co/abc"}, headers=AUTH)
    assert r.status_code == 403
    assert started == []


def test_link_rejects_private_hosts(env, monkeypatch):
    """Loopback, link-local and internal hosts never reach yt-dlp (SSRF)."""
    called = []
    monkeypatch.setattr(server, "extract_link_info", lambda url, **kwargs: called.append(url) or GOOD_INFO)
    for url in ["http://127.0.0.1:18743/ping",
                "http://169.254.169.254/latest/meta-data/",
                "http://localhost/",
                "http://[::1]/"]:
        with TestClient(server.app) as c:
            r = c.get("/link/formats", params={"url": url}, headers=AUTH)
        assert r.status_code == 400, url
    assert called == []


def test_clean_link_still_works(env, monkeypatch):
    monkeypatch.setattr(server, "resolve_link_url", lambda url, **kwargs: url)
    monkeypatch.setattr(server, "extract_link_info", lambda url, **kwargs: GOOD_INFO)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=AUTH)
    assert r.status_code == 200
    assert r.json()["title"] == "Example Clip"


# ---- layer 2b: the page URL yt-dlp ended up at ------------------------------
# A short link whose redirect cannot be resolved here is followed by yt-dlp
# itself, which then reports the real page as webpage_url / original_url.

GENERIC_ADULT_INFO = {
    "id": "x",
    "title": "Clip",
    "ext": "mp4",
    "extractor_key": "Generic",
    "webpage_url": "https://www.pornhub.com/view_video.php?viewkey=abc",
    "original_url": "https://sho.rt/abc",
    "formats": GOOD_INFO["formats"],
}


def test_generic_result_with_adult_webpage_url_is_adult():
    assert server.is_adult_result(GENERIC_ADULT_INFO) is True


def test_generic_result_with_adult_original_url_is_adult():
    info = dict(GENERIC_ADULT_INFO, webpage_url="https://example.com/watch",
                original_url="https://www.xvideos.com/video123/x")
    assert server.is_adult_result(info) is True


def test_clean_result_is_not_adult():
    info = dict(GOOD_INFO, webpage_url="https://example.com/watch",
                original_url="https://example.com/watch")
    assert server.is_adult_result(info) is False


def test_playlist_entries_checked_on_result_too():
    info = {"_type": "playlist", "entries": [GENERIC_ADULT_INFO]}
    assert server.is_adult_result(info) is True


def test_match_filter_blocks_adult_webpage_url():
    with pytest.raises(yt_dlp.utils.DownloadError):
        server.adult_match_filter(GENERIC_ADULT_INFO)


def test_link_formats_blocks_generic_result_with_adult_url(env, monkeypatch):
    monkeypatch.setattr(server, "extract_link_info", lambda url, **kwargs: dict(GENERIC_ADULT_INFO))
    client = TestClient(server.app)
    r = client.get("/link/formats", params={"url": "https://example.com/watch"}, headers=AUTH)
    assert r.status_code == 403
    assert r.json()["detail"] == server.ADULT_BLOCKED


def test_block_code_never_reaches_the_popup_as_an_error_text():
    text = server.public_download_error(Exception("ERROR: " + server.ADULT_BLOCKED))
    assert server.ADULT_BLOCKED not in text
    assert text == "This link is not allowed."
    assert server.public_download_error(Exception("timed out")) == "The site took too long to answer. Try again."


def test_user_facing_block_text_does_not_name_adult_sites():
    src = (Path(__file__).resolve().parents[1] / "src" / "extension" / "i18n.js").read_text(encoding="utf-8")
    texts = re.findall(r"err_link_adult: '([^']*)'", src)
    assert len(texts) == 2
    for text in texts:
        low = text.lower()
        for word in ("adult", "porn", "إباحي", "اباحي"):
            assert word not in low, text
