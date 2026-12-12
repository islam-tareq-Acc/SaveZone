"""Folder picker, subtitles and settings persistence. No YouTube access."""
import json
import sys
import threading

from fastapi.testclient import TestClient
import pytest
import server

H = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "dl")
    (tmp_path / "dl").mkdir()
    server._subtitle_cache.clear()
    return tmp_path


def picker(monkeypatch, code):
    monkeypatch.setenv("SAVEZONE_PICKER_CMD", json.dumps([sys.executable, "-c", code]))
    monkeypatch.setenv("SAVEZONE_PICKER_ALLOW", "1")


def test_settings_merge_keeps_other_keys(env):
    server.write_settings({"save_path": "A"})
    server.write_settings({"subtitles_enabled": True})
    data = json.loads(server.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert data == {"save_path": "A", "subtitles_enabled": True}


def test_parse_langs():
    assert server.parse_langs("ar, en;en  fr-CA") == ["ar", "en", "fr-CA"]
    assert server.parse_langs("../etc, x") == []
    assert server.parse_langs("") == []
    assert len(server.parse_langs(",".join(["aa", "bb", "cc", "dd", "ee", "ff", "gg", "hh"]))) == 6


def test_subtitle_settings_roundtrip_and_validation(env):
    with TestClient(server.app) as c:
        assert c.get("/settings/subtitles", headers=H).json() == {"enabled": False, "langs": "ar,en"}
        r = c.post("/settings/subtitles", json={"enabled": True, "langs": "en, ar"}, headers=H)
        assert r.json()["langs"] == "en,ar" and r.json()["enabled"] is True
        assert c.post("/settings/subtitles", json={"langs": "!!!"}, headers=H).status_code == 400
        assert c.get("/settings/subtitles", headers=H).json()["langs"] == "en,ar"
        assert c.get("/settings/subtitles").status_code == 401
        assert c.post("/settings/subtitles", json={"enabled": False}).status_code == 401


def test_windows_picker_forces_foreground():
    ps = server._WIN_PICKER_PS
    for needle in ("TopMost", "CenterScreen", "SetForegroundWindow",
                   "AttachThreadInput", "AllowSetForegroundWindow", "ForceForeground"):
        assert needle in ps, needle
    assert "Point(-2000, -2000)" not in ps


def test_pick_folder_ok_unicode_and_persisted(env, monkeypatch):
    target = env / "فيديوهات جديدة"
    picker(monkeypatch, f"import sys; sys.stdout.buffer.write({str(target)!r}.encode('utf-8'))")
    with TestClient(server.app) as c:
        r = c.post("/settings/pick_folder", headers=H).json()
        assert r["status"] == "ok" and r["save_path"] == str(target.resolve())
        assert target.is_dir()
        assert c.get("/settings/save_path", headers=H).json()["save_path"] == str(target.resolve())
    assert json.loads(server.SETTINGS_FILE.read_text(encoding="utf-8"))["save_path"] == str(target.resolve())


def test_pick_folder_cancel_keeps_path(env, monkeypatch):
    picker(monkeypatch, "pass")
    with TestClient(server.app) as c:
        r = c.post("/settings/pick_folder", headers=H).json()
        assert r["status"] == "cancelled" and r["save_path"] == str(env / "dl")


def test_pick_folder_unavailable(env, monkeypatch):
    picker(monkeypatch, "import sys; sys.stderr.write('No module named tkinter'); sys.exit(1)")
    with TestClient(server.app) as c:
        r = c.post("/settings/pick_folder", headers=H).json()
        assert r["status"] == "unavailable" and "tkinter" in r["message"]


def test_pick_folder_busy_and_auth(env, monkeypatch):
    picker(monkeypatch, "import time; time.sleep(1.5)")
    with TestClient(server.app) as c:
        assert c.post("/settings/pick_folder").status_code == 401
        t = threading.Thread(target=lambda: c.post("/settings/pick_folder", headers=H))
        t.start()
        import time; time.sleep(0.5)
        assert c.post("/settings/pick_folder", headers=H).json()["status"] == "busy"
        t.join()


def info_with_subs():
    return {"subtitles": {"en": [{"ext": "vtt", "url": "https://x/en.vtt"}, {"ext": "json3", "url": "https://x/en.json3"}]},
            "automatic_captions": {"ar-orig": [{"ext": "json3", "url": "https://x/ar.json3"}],
                                   "ar": [{"ext": "json3", "url": "https://x/ar-tr.json3"}]}}


def test_pick_track_prefers_language_order_then_manual_then_orig():
    t, key, auto = server.pick_caption_track(info_with_subs(), ["ar", "en"])
    assert (key, auto, t["url"]) == ("ar", True, "https://x/ar-tr.json3")
    t, key, auto = server.pick_caption_track(info_with_subs(), ["en", "ar"])
    assert (key, auto) == ("en", False)
    assert server.pick_caption_track(info_with_subs(), ["fr"])[0] is None
    manual_and_auto = {"subtitles": {"ar": [{"ext": "json3", "url": "m"}]}, "automatic_captions": {"ar": [{"ext": "json3", "url": "a"}]}}
    assert server.pick_caption_track(manual_and_auto, ["ar"])[2] is False


def test_parse_json3_cues_cleans_overlap_and_empty():
    data = {"events": [
        {"tStartMs": 0, "dDurationMs": 3000, "segs": [{"utf8": "مرحبا\n"}, {"utf8": " بالعالم"}]},
        {"tStartMs": 2000, "dDurationMs": 2000, "segs": [{"utf8": "Second"}]},
        {"tStartMs": 5000, "dDurationMs": 1000, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 6000, "dDurationMs": 1000},
    ]}
    cues = server.parse_json3_cues(data)
    assert cues == [{"start": 0.0, "end": 2.0, "text": "مرحبا بالعالم"}, {"start": 2.0, "end": 4.0, "text": "Second"}]


class FakeYDL:
    info = {}
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def extract_info(self, *a, **k): return FakeYDL.info


def test_subtitles_endpoint_success_cache_404_and_errors(env, monkeypatch):
    FakeYDL.info = info_with_subs()
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    calls = []
    def fetch(url):
        calls.append(url)
        return {"events": [{"tStartMs": 1000, "dDurationMs": 2000, "segs": [{"utf8": "hello"}]}]}
    monkeypatch.setattr(server, "fetch_subtitle_json", fetch)
    with TestClient(server.app) as c:
        r = c.get("/subtitles/abcdefghijk?lang=en", headers=H)
        assert r.status_code == 200 and r.json()["cues"][0]["text"] == "hello" and r.json()["auto"] is False
        c.get("/subtitles/abcdefghijk?lang=en", headers=H)
        assert len(calls) == 1  # cached
        miss = c.get("/subtitles/abcdefghijk?lang=fr", headers=H)
        assert miss.status_code == 404 and "Available" in miss.json()["detail"]
        assert c.get("/subtitles/abcdefghijk", headers=H).status_code == 200  # stored default langs
        assert c.get("/subtitles/abcdefghijk?lang=en").status_code == 401
        assert c.get("/subtitles/bad!id", headers=H).status_code in (400, 404, 422)
        monkeypatch.setattr(server, "fetch_subtitle_json", lambda u: (_ for _ in ()).throw(OSError("net down")))
        FakeYDL.info = {"subtitles": {"en": [{"ext": "json3", "url": "https://x/other"}]}}
        server._subtitle_cache.clear()
        err = c.get("/subtitles/abcdefghijk?lang=en", headers=H)
        assert err.status_code == 400 and "net down" in err.json()["detail"]


def run_download_capture(monkeypatch, env):
    seen = []
    class Capture:
        def __init__(self, opts): seen.append(opts)
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def download(self, urls): return 0
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", Capture)
    dl_id, _ = server.begin_download_entry("abcdefghijk", "18", "clip.mp4")
    server.run_single_download(dl_id, "abcdefghijk", "18", "clip.mp4")
    return seen


def test_download_options_include_subtitles_only_when_enabled(env, monkeypatch):
    off = run_download_capture(monkeypatch, env)[0]
    assert "writesubtitles" not in off
    server.write_settings({"subtitles_enabled": True, "subtitle_langs": "ar,en"})
    on = run_download_capture(monkeypatch, env)[0]
    assert on["writesubtitles"] and on["writeautomaticsub"] and on["subtitleslangs"] == ["ar", "en"]
    assert any(p["key"] == "FFmpegSubtitlesConvertor" and p["format"] == "srt" for p in on["postprocessors"])


def test_audio_fallback_keeps_extract_audio_with_subtitles(env, monkeypatch):
    server.write_settings({"subtitles_enabled": True})
    seen = []
    class Boom:
        def __init__(self, opts): seen.append(opts)
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def download(self, urls):
            if len(seen) <= 2: raise RuntimeError("format unavailable")
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", Boom)
    dl_id, _ = server.begin_download_entry("abcdefghijk", "140", "a.m4a")
    server.run_single_download(dl_id, "abcdefghijk", "140", "a.m4a")
    # An audio request always ends as audio: extraction is on in every
    # attempt, and the subtitle pass is added on top of it, never instead.
    first = [p["key"] for p in seen[0]["postprocessors"]]
    assert first == ["FFmpegExtractAudio", "FFmpegSubtitlesConvertor"]
    second = [p["key"] for p in seen[1]["postprocessors"]]
    assert second == ["FFmpegExtractAudio"], "the retry without subtitles keeps the audio extraction"
    third = [p["key"] for p in seen[2]["postprocessors"]]
    assert third == ["FFmpegExtractAudio", "FFmpegSubtitlesConvertor"]


def test_windows_picker_command_is_encoded_and_sta(monkeypatch):
    import base64
    monkeypatch.delenv("SAVEZONE_PICKER_CMD", raising=False)
    monkeypatch.delenv("SAVEZONE_PICKER_ALLOW", raising=False)
    monkeypatch.setattr(server.os, "name", "nt")
    cmd = server.folder_picker_command()
    assert cmd[0] == "powershell.exe" and "-STA" in cmd and "-EncodedCommand" in cmd
    script = base64.b64decode(cmd[-1]).decode("utf-16-le")
    assert "FolderBrowserDialog" in script and "TopMost" in script and "SAVEZONE_PICK_INITIAL" in script


# ---- real yt-dlp + real ffmpeg download with a controlled local "YouTube" ----
import http.server
import shutil
import struct
import wave

VTT_AR = "WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nمرحبا بالعالم\n\n00:00:01.500 --> 00:00:03.000\nالسطر الثاني\n"
VTT_EN = "WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nHello world\n"


@pytest.fixture
def fake_site(tmp_path):
    wav = tmp_path / "m.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(struct.pack("<h", 0) * 8000 * 3)
    files = {"/m.wav": (wav.read_bytes(), "audio/wav"),
             "/ar.vtt": (VTT_AR.encode("utf-8"), "text/vtt"),
             "/en.vtt": (VTT_EN.encode("utf-8"), "text/vtt")}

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


def patch_fake_ydl(monkeypatch, base, subs):
    from yt_dlp.extractor.common import InfoExtractor
    real = server.yt_dlp.YoutubeDL

    class FakeIE(InfoExtractor):
        _VALID_URL = r"https?://www\.youtube\.com/watch\?v=(?P<id>[\w-]{11})"
        IE_NAME = "fakeyt"
        def _real_extract(self, url):
            return {"id": self._match_id(url), "title": "Clip", "ext": "wav",
                    "formats": [{"format_id": "18", "url": base + "/m.wav", "ext": "wav", "protocol": "http"}],
                    "subtitles": subs(base), "automatic_captions": {}}

    class FakeYDL(real):
        def __init__(self, params=None, auto_init=True):
            super().__init__(params, auto_init=False)
            self.add_info_extractor(FakeIE())
            self.add_post_processor  # noqa
            for pp in (params or {}).get("postprocessors", []):
                pass
            self._pp_init = True
    # yt-dlp builds postprocessors in get_postprocessor via auto_init; re-run it
    class FakeYDL2(real):
        def __init__(self, params=None, auto_init=True):
            super().__init__(params, auto_init="no_verbose_header")
            self._ies.clear() if hasattr(self, "_ies") else None
            self.add_info_extractor(FakeIE())
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL2)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed")
def test_real_download_writes_srt_sidecars(env, monkeypatch, fake_site):
    server.write_settings({"subtitles_enabled": True, "subtitle_langs": "ar,en"})
    patch_fake_ydl(monkeypatch, fake_site, lambda b: {
        "ar": [{"url": b + "/ar.vtt", "ext": "vtt"}], "en": [{"url": b + "/en.vtt", "ext": "vtt"}]})
    dl_id, _ = server.begin_download_entry("abcdefghijk", "18", "clip.mp4")
    server.run_single_download(dl_id, "abcdefghijk", "18", "clip.mp4")
    names = sorted(p.name for p in (env / "dl").rglob("*") if p.is_file())
    assert "clip.wav" in names
    assert "clip.ar.srt" in names and "clip.en.srt" in names, names
    ar = (env / "dl" / "clip.ar.srt").read_text(encoding="utf-8")
    assert "مرحبا بالعالم" in ar and "00:00:00,000 --> 00:00:01,500" in ar
    assert not any(n.endswith(".vtt") for n in names)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed")
def test_real_download_succeeds_when_caption_fetch_fails(env, monkeypatch, fake_site):
    server.write_settings({"subtitles_enabled": True, "subtitle_langs": "ar"})
    patch_fake_ydl(monkeypatch, fake_site, lambda b: {"ar": [{"url": b + "/missing.vtt", "ext": "vtt"}]})
    dl_id, _ = server.begin_download_entry("abcdefghijk", "18", "clip.mp4")
    server.run_single_download(dl_id, "abcdefghijk", "18", "clip.mp4")
    names = sorted(p.name for p in (env / "dl").rglob("*") if p.is_file())
    assert "clip.wav" in names and not any(n.endswith(".srt") for n in names), names


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed")
def test_real_download_without_subtitles_setting_has_no_srt(env, monkeypatch, fake_site):
    patch_fake_ydl(monkeypatch, fake_site, lambda b: {"ar": [{"url": b + "/ar.vtt", "ext": "vtt"}]})
    dl_id, _ = server.begin_download_entry("abcdefghijk", "18", "clip.mp4")
    server.run_single_download(dl_id, "abcdefghijk", "18", "clip.mp4")
    names = sorted(p.name for p in (env / "dl").rglob("*") if p.is_file())
    assert names == ["clip.wav"], names
