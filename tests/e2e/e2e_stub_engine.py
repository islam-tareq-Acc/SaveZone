"""A stub engine for driving the extension end to end without YouTube.

It answers the same routes the real engine answers, with the same shapes, so
the extension's own flows (toggle, navigation, second tab, refresh, error
card) can be driven in a real Chrome. Every request is appended to
/tmp/stub-engine.log so the driver can prove which video id each flow asked
about, in order.

This is a test fixture only. It is never packaged.
"""

import json
import struct
import time
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import Response

AUTH = "savezone-local-2026"
LOG = Path("/tmp/stub-engine.log")

app = FastAPI()


def note(line: str) -> None:
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"{time.time():.3f} {line}\n")


def require_auth(token):
    if token != AUTH:
        raise HTTPException(status_code=401, detail="Unauthorized")


def wav_bytes(seconds: float = 1.0, rate: int = 8000) -> bytes:
    frames = int(seconds * rate)
    data = b"\x00\x00" * frames
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    return header + b"data" + struct.pack("<I", len(data)) + data


@app.get("/ping")
def ping():
    return {"status": "ok", "engine": "stub", "instance": "stub-1", "uptime_s": 1.0,
            "version": "1.1.0-stub", "ytdlp_version": "stub", "ytdlp_age_days": 0,
            "ytdlp_stale": False, "ytdlp_update": {}, "restart_pending": False,
            "ffmpeg_ok": True}


@app.get("/diagnostics")
def diagnostics(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    return {
        "engine": {"version": "1.1.0-stub", "instance": "stub-1", "uptime_s": 1.0, "mode": "manual"},
        "ytdlp": {"version": "stub", "age_days": 0, "stale": False, "update": {}},
        "javascript": {"found": True, "name": "stub", "path": "/stub", "version": "stub",
                       "ejs": "stub", "download": {}, "minimum": {}},
        "cookies": {"present": False, "sites": [], "signed_in": False, "stale": False},
        "clients": {"playback_attempts": ["visionos"], "last_used": "visionos"},
        "last_stream_failure": None,
        "ffmpeg_ok": True,
    }


@app.get("/settings/session-cookies")
def cookies(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    return {"session": False, "session_at": 0, "session_stale": False, "session_signed_in": False,
            "session_site": "", "session_count": 0, "session_sites": []}


@app.get("/formats/{video_id}")
def formats(video_id: str, x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    note(f"FORMATS {video_id}")
    return {
        "title": f"Stub video {video_id}",
        "audio_formats": [{"format_id": "251", "ext": "webm", "acodec": "opus", "abr": 128,
                           "filesize": 1000, "label": "128 kbps"}],
        "audio_formats_all": [{"format_id": "251", "ext": "webm", "acodec": "opus", "abr": 128}],
        "video_formats": [], "video_formats_all": [],
        "video_basic": {"format_id": "18", "ext": "mp4", "height": 360},
        "video_formats_basic": [], "audio_formats_basic": [],
    }


@app.get("/stream/{video_id}")
def stream(video_id: str, request: Request, format_id: str | None = None,
           refresh: int = 0, x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    note(f"STREAM {video_id} refresh={refresh} format={format_id}")
    if video_id.startswith("slow"):
        # A request that is still in flight when the page navigates away: the
        # race that used to throw "Cannot read properties of null".
        time.sleep(2.5)
    base = str(request.base_url).rstrip("/")
    return {
        "url": f"{base}/audio/{video_id}?t={AUTH}",
        "play_url": f"{base}/audio/{video_id}?t={AUTH}",
        "title": f"Stub video {video_id}",
        "artist": "Stub",
        "duration": 1,
        "bitrate": 128,
        "formats": [{"format_id": "251", "ext": "webm", "acodec": "opus", "vcodec": "none",
                     "abr": 128, "url": f"{base}/audio/{video_id}?t={AUTH}"}],
        "current_format_id": "251",
        "audio_languages": [],
    }


@app.get("/audio/{video_id}")
def audio(video_id: str, t: str | None = None):
    if t != AUTH:
        raise HTTPException(status_code=401, detail="Unauthorized")
    note(f"AUDIO {video_id}")
    return Response(content=wav_bytes(), media_type="audio/wav")


@app.post("/settings/volume")
def volume():
    return {"status": "ok"}


@app.get("/downloads/status")
def downloads(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    return {"downloads": []}
