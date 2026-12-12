"""Any-link downloader: /link/formats and /link/start (yt-dlp sites beyond YouTube)."""
import http.server
import shutil
import struct
import threading
import time
import wave

import pytest
from fastapi.testclient import TestClient

import server

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    return tmp_path


@pytest.fixture
def fake_site(tmp_path):
    wav = tmp_path / "m.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(struct.pack("<h", 0) * 8000 * 3)
    files = {"/m.wav": (wav.read_bytes(), "audio/wav")}

    class H_(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            hit = files.get(self.path)
            if not hit:
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("Content-Type", hit[1]); self.send_header("Content-Length", str(len(hit[0])))
            self.end_headers(); self.wfile.write(hit[0])

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H_)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def patch_link_ydl(monkeypatch, base, playlist=False):
    """Register a fake extractor for clips.example.com on the real yt-dlp core."""
    from yt_dlp.extractor.common import InfoExtractor
    real = server.yt_dlp.YoutubeDL

    class FakeIE(InfoExtractor):
        _VALID_URL = r"https?://clips\.example\.com/watch/(?P<id>\w+)"
        IE_NAME = "fakeclips"
        def _real_extract(self, url):
            if playlist:
                return {"_type": "playlist", "id": "pl1", "title": "PL", "entries": []}
            return {"id": self._match_id(url), "title": "Example Clip", "ext": "wav",
                    "extractor_key": "FakeClips", "duration": 3,
                    "formats": [
                        {"format_id": "main", "url": base + "/m.wav", "ext": "wav",
                         "protocol": "http", "vcodec": "none", "acodec": "wav", "abr": 128},
                    ]}

    class FakeYDL(real):
        def __init__(self, params=None, auto_init=True):
            super().__init__(params, auto_init="no_verbose_header")
            if hasattr(self, "_ies"):
                self._ies.clear()
            self.add_info_extractor(FakeIE())
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)


def test_sanitize_link_url_validation():
    assert server.sanitize_link_url(" https://a.b/c ") == "https://a.b/c"
    for bad in ("", "ftp://a.b/c", "javascript:alert(1)", "https://a.b/c d",
                "https://user:pw@a.b/c", "x" * 3000):
        with pytest.raises(Exception):
            server.sanitize_link_url(bad)


def test_link_formats_requires_auth(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"})
        assert r.status_code == 401


def test_link_formats_returns_title_and_formats(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=AUTH)
        assert r.status_code == 200
        data = r.json()
        assert data["title"] == "Example Clip"
        assert data["extractor"] == "FakeClips"
        assert data["audio_formats_all"][0]["format_id"] == "main"


def test_link_formats_unsupported_site_400(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://unknown.example/watch/abc"}, headers=AUTH)
        assert r.status_code == 400


def test_link_formats_playlist_rejected(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site, playlist=True)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=AUTH)
        assert r.status_code == 400 and "playlist" in r.json()["detail"].lower()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed")
def test_link_start_downloads_file(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    with TestClient(server.app) as c:
        r = c.get("/link/start", params={
            "url": "https://clips.example.com/watch/abc",
            "format_id": "main",
            "filename": "clip.wav"}, headers=AUTH)
        assert r.status_code == 200
        dl_id = r.json()["download_id"]
        for _ in range(100):
            st = c.get("/downloads/status", headers=AUTH).json()["downloads"]
            entry = next((d for d in st if d["id"] == dl_id), None)
            if entry and entry["state"] in ("finished", "error"):
                break
            time.sleep(0.1)
        assert entry["state"] == "finished", entry
        out = env / "dl" / "clip.wav"
        assert out.exists() and out.stat().st_size > 0


def test_link_download_falls_back_to_best_not_itag18(env, monkeypatch, fake_site):
    """On generic sites the format fallback must be 'best', never YouTube itag 18."""
    patch_link_ydl(monkeypatch, fake_site)
    seen = []
    real_ydl = server.yt_dlp.YoutubeDL

    class Capture(real_ydl):
        def __init__(self, params=None, auto_init=True):
            seen.append((params or {}).get("format"))
            super().__init__(params, auto_init=auto_init)
        def download(self, urls):
            if seen.count("missing-fmt") == 1 and (self.params or {}).get("format") == "missing-fmt":
                raise RuntimeError("Requested format not available")
            return super().download(urls)

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", Capture)
    dl_id, _ = server.begin_download_entry(
        "link_test", "missing-fmt", "clip.wav", source_url="https://clips.example.com/watch/abc")
    server.run_single_download(
        dl_id, "link_test", "missing-fmt", "clip.wav", source_url="https://clips.example.com/watch/abc")
    assert seen[:2] == ["missing-fmt", "best"], seen
    assert "18" not in seen


def test_link_resume_uses_source_url(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    captured = []
    real_ydl = server.yt_dlp.YoutubeDL

    class Capture(real_ydl):
        def download(self, urls):
            captured.extend(urls)
            return super().download(urls)

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", Capture)
    with TestClient(server.app) as c:
        r = c.get("/link/start", params={
            "url": "https://clips.example.com/watch/abc",
            "format_id": "main",
            "filename": "clip.wav"}, headers=AUTH)
        dl_id = r.json()["download_id"]
        for _ in range(100):
            st = c.get("/downloads/status", headers=AUTH).json()["downloads"]
            entry = next((d for d in st if d["id"] == dl_id), None)
            if entry and entry["state"] == "finished":
                break
            time.sleep(0.1)
        # Force a resume cycle and confirm the pasted URL is the target again.
        with server._downloads_lock:
            server.ACTIVE_DOWNLOADS[dl_id]["state"] = "paused"
        r = c.get(f"/downloads/{dl_id}/resume", headers=AUTH)
        assert r.status_code == 200
        for _ in range(100):
            with server._downloads_lock:
                if server.ACTIVE_DOWNLOADS[dl_id]["state"] in ("finished", "error"):
                    break
            time.sleep(0.1)
    assert captured and all(u == "https://clips.example.com/watch/abc" for u in captured)


def test_resolve_link_url_follows_redirect(env, fake_site, monkeypatch):
    # The local server stands in for a remote site; the SSRF guard has its own
    # test, so let this one exercise redirect unwrapping only.
    monkeypatch.setattr(server, "is_private_host", lambda host: False)
    # /r redirects to the media URL on the same local server
    import urllib.request as ur
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path == "/r":
                self.send_response(302)
                self.send_header("Location", fake_site + "/m.wav")
                self.end_headers(); return
            self.send_response(404); self.end_headers()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        final = server.resolve_link_url(f"http://127.0.0.1:{srv.server_port}/r")
        assert final == fake_site + "/m.wav"
    finally:
        srv.shutdown()


def test_resolve_link_url_falls_back_on_error():
    assert server.resolve_link_url("http://127.0.0.1:1/nothing") == "http://127.0.0.1:1/nothing"


def test_link_formats_retries_once_then_succeeds(env, monkeypatch, fake_site):
    calls = {"n": 0}
    class Flaky:
        def __init__(self, opts=None): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient guest-page failure")
            return {"id": "x", "title": "Retried", "extractor_key": "Fake",
                    "formats": []}
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", Flaky)
    monkeypatch.setattr(server.time, "sleep", lambda *_: None)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=AUTH)
        assert r.status_code == 200 and r.json()["title"] == "Retried"
    assert calls["n"] == 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed")
def test_link_start_unwraps_redirect_before_download(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    # The local server stands in for a remote shortener; the SSRF guard has its
    # own test, so this one keeps testing redirect unwrapping.
    monkeypatch.setattr(server, "is_private_host", lambda host: False)
    # local shortener that 302s to the (fake) canonical clips URL
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path == "/s":
                self.send_response(302)
                self.send_header("Location", "https://clips.example.com/watch/abc")
                self.end_headers(); return
            self.send_response(404); self.end_headers()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        short = f"http://127.0.0.1:{srv.server_port}/s"
        with TestClient(server.app) as c:
            r = c.get("/link/start", params={
                "url": short, "format_id": "main", "filename": "clip.wav"}, headers=AUTH)
            assert r.status_code == 200
            dl_id = r.json()["download_id"]
            for _ in range(100):
                st = c.get("/downloads/status", headers=AUTH).json()["downloads"]
                entry = next((d for d in st if d["id"] == dl_id), None)
                if entry and entry["state"] in ("finished", "error"):
                    break
                time.sleep(0.1)
            assert entry["state"] == "finished", entry
            assert (env / "dl" / "clip.wav").exists()
    finally:
        srv.shutdown()


def test_link_formats_keeps_unknown_codec_progressive_video(env, monkeypatch, fake_site):
    """LinkedIn-style formats: mp4 with vcodec/acodec unknown must not be dropped."""
    from yt_dlp.extractor.common import InfoExtractor
    real = server.yt_dlp.YoutubeDL

    class FakeIE(InfoExtractor):
        _VALID_URL = r"https?://clips\.example\.com/watch/(?P<id>\w+)"
        IE_NAME = "fakeclips"
        def _real_extract(self, url):
            return {"id": self._match_id(url), "title": "Clip", "ext": "mp4",
                    "formats": [
                        {"format_id": "0", "url": fake_site + "/m.wav", "ext": "mp4",
                         "protocol": "https", "tbr": 74},
                        {"format_id": "1", "url": fake_site + "/m.wav", "ext": "mp4",
                         "protocol": "https", "tbr": 166},
                    ]}

    class FakeYDL(real):
        def __init__(self, params=None, auto_init=True):
            super().__init__(params, auto_init="no_verbose_header")
            if hasattr(self, "_ies"):
                self._ies.clear()
            self.add_info_extractor(FakeIE())
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    with TestClient(server.app) as c:
        r = c.get("/link/formats", params={"url": "https://clips.example.com/watch/abc"}, headers=AUTH)
        assert r.status_code == 200
        data = r.json()
        assert len(data["video_formats_all"]) == 2
        labels = {f["quality_label"] for f in data["video_formats_all"]}
        assert labels == {"74 kbps", "166 kbps"}
