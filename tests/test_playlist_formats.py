"""A playlist batch asks every entry for ONE quality, and the entries of a
playlist do not share one format list.

The bug this file is built around: the picker was drawn from the playlist's
first video, the batch then asked every other video for that exact format id,
and the first entry without it answered "Requested format is not available" —
which the popup showed as "This video does not offer that format".

Two halves:
  * the selector must resolve on every shape an entry can have (no audio-only
    stream, no high resolution, a single short muxed file);
  * the batch must still download real files, checked with ffprobe.
"""
import http.server
import shutil
import subprocess
import threading

import pytest
from fastapi.testclient import TestClient

import server

AUTH = {"x_savezone_auth": server.API_AUTH_TOKEN}
HAS_FFMPEG = shutil.which("ffmpeg") is not None
HAS_FFPROBE = shutil.which("ffprobe") is not None


# ── format shapes ────────────────────────────────────────────────────────
# What yt-dlp reports for one entry, trimmed to the fields selection reads.

def fmt(format_id, vcodec, acodec, height=None, ext="mp4", abr=None, tbr=None):
    entry = {
        "format_id": format_id, "vcodec": vcodec, "acodec": acodec,
        "ext": ext, "url": f"http://example.invalid/{format_id}",
        "protocol": "http",
    }
    if height:
        entry.update(height=height, width=height * 16 // 9)
    if abr:
        entry["abr"] = abr
    entry["tbr"] = tbr if tbr is not None else (height or 0) + (abr or 0)
    return entry


RICH = [
    fmt("137", "avc1", "none", 1080),
    fmt("136", "avc1", "none", 720),
    fmt("140", "none", "mp4a", ext="m4a", abr=128),
    fmt("251", "none", "opus", ext="webm", abr=160),
]
NO_HIGH_RES = [
    fmt("135", "avc1", "none", 480),
    fmt("140", "none", "mp4a", ext="m4a", abr=128),
]
NO_AUDIO_ONLY = [fmt("18", "avc1", "mp4a", 360)]          # one muxed file
SHORT = [
    fmt("242", "avc1", "none", 240),
    fmt("139", "none", "mp4a", ext="m4a", abr=48),
]

SHAPES = {
    "rich": RICH,
    "no-high-res": NO_HIGH_RES,
    "no-audio-only": NO_AUDIO_ONLY,
    "short": SHORT,
}


def resolve(selector, formats):
    """Run a selector through yt-dlp's own engine against one entry's formats.

    Returns the format ids it picks (empty when nothing matches, which is the
    case yt-dlp reports as "Requested format is not available").
    """
    ydl = server.yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True})
    # yt-dlp sorts an entry's formats itself before it selects, and the
    # selector reads that order, so sort here too or this tests list order.
    info = {"formats": [dict(f) for f in formats]}
    ydl.sort_formats(info)
    picker = ydl.build_format_selector(selector)
    context = {
        "formats": info["formats"],
        "has_merged_format": any(
            f["vcodec"] != "none" and f["acodec"] != "none" for f in formats
        ),
        "incomplete_formats": False,
    }
    return [f["format_id"] for f in picker(context)]


def picks(picked, format_id):
    """True when a picked id (or merged pair like "137+251") contains it."""
    return any(part == format_id for item in picked for part in item.split("+"))


# ── the selector itself ──────────────────────────────────────────────────


def test_a_video_batch_selector_resolves_on_every_entry_shape():
    selector = server.batch_format_selector(
        "video", None, server.FormatSpec(height=1080)
    )
    for name, formats in SHAPES.items():
        picked = resolve(selector, formats)
        assert picked, f"{name} has nothing this selector can pick: {selector}"


def test_a_video_batch_picks_the_height_the_picker_offered_when_it_exists():
    selector = server.batch_format_selector(
        "video", None, server.FormatSpec(height=1080)
    )
    assert picks(resolve(selector, RICH), "137")
    # and the closest it does have when it does not
    assert picks(resolve(selector, NO_HIGH_RES), "135")


def test_the_picked_format_is_tried_first_and_then_falls_back():
    # What the popup sends: the first video's exact format id, plus the spec.
    selector = server.batch_format_selector(
        "video", "137+bestaudio", server.FormatSpec(height=1080)
    )
    assert selector.startswith("137+bestaudio/")
    # The entry that has 137 gets exactly what was offered...
    assert picks(resolve(selector, RICH), "137")
    # ...and an entry that does not still downloads instead of failing.
    for name in ("no-high-res", "no-audio-only", "short"):
        assert resolve(selector, SHAPES[name]), name


def test_an_audio_batch_selector_stays_audio_only_and_resolves():
    selector = server.batch_format_selector(
        "audio", None, server.FormatSpec(abr=128)
    )
    assert selector.startswith("bestaudio[ext=m4a][abr<=128]/")
    assert "/best" not in selector.replace("bestaudio", ""), (
        "an audio batch must not reach for a complete video file"
    )
    for name in ("rich", "no-high-res", "short"):
        picked = resolve(selector, SHAPES[name])
        assert picked, name
        chosen = [f for f in SHAPES[name] if picks(picked, f["format_id"])]
        assert chosen and all(f["vcodec"] == "none" for f in chosen), name
    # A muxed-only entry has no audio-only stream for this selector; the
    # single-download fallback (complete file + track extraction) covers it,
    # and the real-download test below proves the saved file is still audio.
    assert resolve(selector, NO_AUDIO_ONLY) == []


def test_an_audio_pick_is_tried_first_then_the_audio_chain():
    selector = server.batch_format_selector(
        "audio", "251", server.FormatSpec(abr=128)
    )
    assert selector.startswith("251/")
    assert picks(resolve(selector, RICH), "251")
    assert resolve(selector, NO_HIGH_RES), "an entry without 251 still downloads"


@pytest.mark.parametrize("bad", ["", "   ", "137; rm -rf /", "best\nrm", "a" * 200])
def test_a_format_id_that_is_not_one_is_dropped(bad):
    assert server.sanitize_format_selector(bad) is None
    selector = server.batch_format_selector(
        "video", bad, server.FormatSpec(height=720)
    )
    assert not selector.startswith(bad.strip()) if bad.strip() else True
    assert "bestvideo" in selector


def test_the_kind_default_is_unchanged_when_nothing_was_picked():
    assert server.batch_format_selector("video", None) == "bestvideo+bestaudio/best"
    assert server.batch_format_selector("audio", None) == "bestaudio[ext=m4a]/bestaudio"


# ── endpoints store the quality, not one entry's format id ───────────────


@pytest.fixture
def no_worker(monkeypatch):
    monkeypatch.setattr(
        server.threading, "Thread",
        lambda *a, **k: type("T", (), {
            "start": lambda self: None,
            "__init__": lambda self, *a, **k: None,
        })(),
    )


@pytest.fixture
def clean_batches():
    server.PLAYLIST_BATCHES.clear()
    server.ACTIVE_DOWNLOADS.clear()
    yield
    server.PLAYLIST_BATCHES.clear()
    server.ACTIVE_DOWNLOADS.clear()


def _playlist_start(monkeypatch, tmp_path, body_overrides):
    entries = [
        {"video_id": f"aaaaaaaaa0{i}", "title": f"V{i}"} for i in range(1, 4)
    ]
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    monkeypatch.setattr(
        server, "extract_playlist_entries", lambda *a, **k: ("My List", entries)
    )
    body = server.PlaylistStartRequest(playlist_id="PLtest_formats", **body_overrides)
    import asyncio
    return asyncio.run(server.playlist_start(body=body, **AUTH))


def test_playlist_start_keeps_the_spec_and_sanitises_the_id(
    monkeypatch, tmp_path, no_worker, clean_batches
):
    result = _playlist_start(monkeypatch, tmp_path, {
        "kind": "video",
        "format_id": "137+bestaudio",
        "format_spec": {"height": 1080, "fps": 30, "has_audio": False},
    })
    batch = server.PLAYLIST_BATCHES[result["batch_id"]]
    assert batch["format_id"] == "137+bestaudio"
    assert batch["format_spec"]["height"] == 1080
    selector = server.batch_format_selector(
        batch["kind"], batch["format_id"], batch["format_spec"]
    )
    assert "bestvideo[height<=1080]+bestaudio" in selector


def test_playlist_start_drops_a_junk_format_id(
    monkeypatch, tmp_path, no_worker, clean_batches
):
    result = _playlist_start(monkeypatch, tmp_path, {
        "kind": "video", "format_id": "137; reboot",
        "format_spec": {"height": 720},
    })
    batch = server.PLAYLIST_BATCHES[result["batch_id"]]
    assert batch["format_id"] is None
    selector = server.batch_format_selector(
        batch["kind"], batch["format_id"], batch["format_spec"]
    )
    assert selector.startswith("bestvideo[height<=720]+bestaudio/")


def test_link_playlist_start_keeps_the_spec(
    monkeypatch, tmp_path, no_worker, clean_batches
):
    entries = [
        {"url": f"https://clips.example.com/watch/v{i}", "video_id": f"v{i}",
         "title": f"V{i}", "duration": 1}
        for i in range(1, 3)
    ]
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    monkeypatch.setattr(server, "ensure_link_allowed", lambda url: url)
    monkeypatch.setattr(server, "resolve_link_url", lambda url: url)
    monkeypatch.setattr(
        server, "extract_link_playlist_entries", lambda url, **k: ("PL", entries)
    )
    body = server.LinkPlaylistStartRequest(
        url="https://clips.example.com/playlist/1", kind="video",
        format_id="137+bestaudio", format_spec={"height": 1080}, cookies=0,
    )
    result = server.start_link_playlist(body=body, **AUTH)
    batch = server.PLAYLIST_BATCHES[result["batch_id"]]
    assert batch["format_spec"]["height"] == 1080
    assert batch["use_session_cookies"] is False


# ── the worker, against entries with different format sets ───────────────


def test_the_batch_worker_downloads_every_shape(monkeypatch, tmp_path, clean_batches):
    """One selector, four entries that do not share a format list."""
    import time

    batch = {
        "id": "batch-shapes",
        "playlist_id": "PLshapes",
        "title": "Shapes",
        "kind": "video",
        "format_id": "137+bestaudio",
        "format_spec": {"height": 1080},
        "state": "running",
        "dir": str(tmp_path),
        "entries": [
            {"video_id": name, "title": name, "status": "pending",
             "dl_id": None, "error": None}
            for name in SHAPES
        ],
        "stats": {"done": 0, "failed": 0, "total": len(SHAPES)},
        "created_at": time.time(),
        "completed_at": None,
    }
    server.PLAYLIST_BATCHES[batch["id"]] = batch
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_DELAY_S", 0)

    seen = {}

    def fake_begin(video_id, format_id, safe_filename, **kwargs):
        return f"dl-{video_id}", False

    def fake_run(dl_id, video_id, format_id, safe_filename, **kwargs):
        # yt-dlp's own answer for this entry and this selector.
        picked = resolve(format_id, SHAPES[video_id])
        seen[video_id] = (format_id, picked)
        return "finished" if picked else "error"

    monkeypatch.setattr(server, "begin_download_entry", fake_begin)
    monkeypatch.setattr(server, "run_single_download", fake_run)

    server.playlist_batch_worker(batch["id"])

    assert batch["stats"] == {"done": 4, "failed": 0, "total": 4}, (
        {e["title"]: e["status"] for e in batch["entries"]}
    )
    # The exact pick is offered to every entry, and every entry answered.
    assert all(picked for _, picked in seen.values())


# ── real downloads, checked with ffprobe ─────────────────────────────────


def _ffmpeg(*args):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True, capture_output=True,
    )


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """Real files: video-only streams, audio-only streams, one muxed file."""
    root = tmp_path_factory.mktemp("media")

    def video(name, size, seconds, audio=False):
        out = root / name
        args = ["-f", "lavfi", "-i", f"testsrc=size={size}:rate=15:duration={seconds}"]
        if audio:
            args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                     "-c:a", "aac", "-b:a", "96k"]
        else:
            args += ["-an"]
        args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                 "-movflags", "+faststart", str(out)]
        _ffmpeg(*args)
        return out

    def audio(name, bitrate, seconds=1):
        out = root / name
        _ffmpeg("-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                "-c:a", "aac", "-b:a", bitrate, str(out))
        return out

    return {
        "v1080": video("v1080.mp4", "1920x1080", 1),
        "v360": video("v360.mp4", "640x360", 1),
        "v240": video("v240.mp4", "320x240", 0.4),
        "mux360": video("mux360.mp4", "640x360", 1, audio=True),
        "a128": audio("a128.m4a", "128k"),
        "a48": audio("a48.m4a", "48k"),
    }


@pytest.fixture
def site(media):
    routes = {
        "/v1080.mp4": media["v1080"], "/v360.mp4": media["v360"],
        "/v240.mp4": media["v240"], "/mux360.mp4": media["mux360"],
        "/a128.m4a": media["a128"], "/a48.m4a": media["a48"],
    }
    blobs = {path: (f.read_bytes(), "video/mp4" if f.suffix == ".mp4" else "audio/mp4")
             for path, f in routes.items()}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            hit = blobs.get(self.path)
            if not hit:
                self.send_response(404)
                self.end_headers()
                return
            body, kind = hit
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def patch_shapes_ydl(monkeypatch, base):
    """A site whose four videos have four different format lists."""
    from yt_dlp.extractor.common import InfoExtractor
    real = server.yt_dlp.YoutubeDL

    sets = {
        "rich": [
            {"format_id": "137", "url": base + "/v1080.mp4", "ext": "mp4",
             "protocol": "http", "vcodec": "avc1.4d401f", "acodec": "none",
             "height": 1080, "width": 1920, "tbr": 2000},
            {"format_id": "136", "url": base + "/v360.mp4", "ext": "mp4",
             "protocol": "http", "vcodec": "avc1.4d401e", "acodec": "none",
             "height": 360, "width": 640, "tbr": 800},
            {"format_id": "140", "url": base + "/a128.m4a", "ext": "m4a",
             "protocol": "http", "vcodec": "none", "acodec": "mp4a.40.2",
             "abr": 128, "tbr": 128},
        ],
        "no-high-res": [
            {"format_id": "134", "url": base + "/v360.mp4", "ext": "mp4",
             "protocol": "http", "vcodec": "avc1.4d401e", "acodec": "none",
             "height": 360, "width": 640, "tbr": 800},
            {"format_id": "140", "url": base + "/a128.m4a", "ext": "m4a",
             "protocol": "http", "vcodec": "none", "acodec": "mp4a.40.2",
             "abr": 128, "tbr": 128},
        ],
        "no-audio-only": [
            # One complete file: no separate audio stream anywhere.
            {"format_id": "18", "url": base + "/mux360.mp4", "ext": "mp4",
             "protocol": "http", "vcodec": "avc1.4d401e", "acodec": "mp4a.40.2",
             "height": 360, "width": 640, "tbr": 928},
        ],
        "short": [
            {"format_id": "242", "url": base + "/v240.mp4", "ext": "mp4",
             "protocol": "http", "vcodec": "avc1.4d4015", "acodec": "none",
             "height": 240, "width": 320, "tbr": 200},
            {"format_id": "139", "url": base + "/a48.m4a", "ext": "m4a",
             "protocol": "http", "vcodec": "none", "acodec": "mp4a.40.2",
             "abr": 48, "tbr": 48},
        ],
    }

    class ShapeIE(InfoExtractor):
        _VALID_URL = r"https?://shapes\.example\.com/watch/(?P<id>\w[\w-]*)"
        IE_NAME = "shapes"

        def _real_extract(self, url):
            video_id = self._match_id(url)
            return {
                "id": video_id, "title": video_id.title(), "extractor_key": "Shapes",
                "formats": sets[video_id],
            }

    class ShapeYDL(real):
        def __init__(self, params=None, auto_init=True):
            super().__init__(params, auto_init="no_verbose_header")
            if hasattr(self, "_ies"):
                self._ies.clear()
            self.add_info_extractor(ShapeIE())

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", ShapeYDL)


def _make_real_batch(tmp_path, kind, format_id, spec):
    import time
    batch_dir = tmp_path / "out"
    batch_dir.mkdir(exist_ok=True)
    names = ["rich", "no-high-res", "no-audio-only", "short"]
    batch = {
        "id": f"batch-{kind}",
        "playlist_id": f"link:shapes-{kind}",
        "title": f"Shapes {kind}",
        "kind": kind,
        "format_id": format_id,
        "format_spec": spec,
        "state": "running",
        "dir": str(batch_dir),
        "source_url": "https://shapes.example.com/playlist/1",
        "use_session_cookies": False,
        "entries": [
            {"video_id": name, "title": name, "status": "pending", "dl_id": None,
             "error": None,
             "source_url": f"https://shapes.example.com/watch/{name}"}
            for name in names
        ],
        "stats": {"done": 0, "failed": 0, "total": len(names)},
        "created_at": time.time(),
        "completed_at": None,
    }
    server.PLAYLIST_BATCHES[batch["id"]] = batch
    return batch, batch_dir


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", str(path)],
        check=True, capture_output=True, text=True,
    )
    import json
    return json.loads(out.stdout)


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(not (HAS_FFMPEG and HAS_FFPROBE), reason="ffmpeg/ffprobe needed")
def test_real_video_batch_downloads_every_entry(tmp_path, monkeypatch, media, site):
    """Drive the real worker: real downloads, real merge, ffprobe every file."""
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "out")
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_DELAY_S", 0)
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_YOUTUBE_DELAY_S", 0)
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    server.PLAYLIST_BATCHES.clear()
    server.ACTIVE_DOWNLOADS.clear()
    patch_shapes_ydl(monkeypatch, site)

    batch, out_dir = _make_real_batch(
        tmp_path, "video", "137+bestaudio", {"height": 1080, "has_audio": False}
    )
    server.playlist_batch_worker(batch["id"])

    assert batch["stats"]["failed"] == 0, [
        (e["title"], e["error"]) for e in batch["entries"] if e["status"] != "done"
    ]
    files = sorted(out_dir.iterdir())
    assert len(files) == 4, [f.name for f in files]
    heights = {}
    for path in files:
        info = probe(path)
        kinds = {s["codec_type"] for s in info["streams"]}
        print("ffprobe", path.name, sorted(kinds), [
            (s["codec_name"], s.get("height") or s.get("bit_rate"))
            for s in info["streams"]
        ])
        assert "video" in kinds, f"{path.name} has no video stream"
        assert "audio" in kinds, f"{path.name} has no audio stream"
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        entry_name = path.name.split(" - ", 1)[1].rsplit(".", 1)[0]
        heights[entry_name] = int(video["height"])
    # Each entry got the closest it has to the offered 1080p.
    assert heights == {
        "rich": 1080, "no-high-res": 360, "no-audio-only": 360, "short": 240,
    }, heights


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(not (HAS_FFMPEG and HAS_FFPROBE), reason="ffmpeg/ffprobe needed")
def test_real_audio_batch_saves_audio_for_every_entry(tmp_path, monkeypatch, media, site):
    """Including the entry that only offers a complete file: it is extracted."""
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "out")
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_DELAY_S", 0)
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_YOUTUBE_DELAY_S", 0)
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    server.PLAYLIST_BATCHES.clear()
    server.ACTIVE_DOWNLOADS.clear()
    patch_shapes_ydl(monkeypatch, site)

    batch, out_dir = _make_real_batch(
        tmp_path, "audio", "140", {"abr": 128}
    )
    server.playlist_batch_worker(batch["id"])

    assert batch["stats"]["failed"] == 0, [
        (e["title"], e["error"]) for e in batch["entries"] if e["status"] != "done"
    ]
    files = sorted(out_dir.iterdir())
    assert len(files) == 4, [f.name for f in files]
    for path in files:
        assert path.suffix == ".m4a", path.name
        info = probe(path)
        kinds = {s["codec_type"] for s in info["streams"]}
        print("ffprobe", path.name, sorted(kinds), [
            (s["codec_name"], s.get("bit_rate")) for s in info["streams"]
        ])
        assert kinds == {"audio"}, f"{path.name} is not audio-only: {kinds}"
