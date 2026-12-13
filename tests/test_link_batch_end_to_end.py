"""End to end through the endpoints: a real batch, real downloads, ffprobe.

Same shapes as the worker tests, but the request goes in where the popup's
request goes (/link/playlist/start), the batch is driven by the real worker,
and every file that lands is probed: streams, duration and size.
"""
import json
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

import server

# the media files and the HTTP server that serves them
from tests.test_playlist_formats import media, site  # noqa: F401

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
VIDEO_URL = "https://shapes.example.com/playlist/four"


@pytest.fixture
def engine(tmp_path, monkeypatch, media, site):
    """A real app, a real downloader, real files served over HTTP."""
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path / "out")
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_DELAY_S", 0)
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_YOUTUBE_DELAY_S", 0)
    monkeypatch.setattr(server, "ensure_link_allowed", lambda url: url)
    server.PLAYLIST_BATCHES.clear()
    server.ACTIVE_DOWNLOADS.clear()
    patch_shapes_ydl(monkeypatch, site)
    return tmp_path


def patch_shapes_ydl(monkeypatch, base):
    """A site with a four-entry playlist whose entries differ in what they offer."""
    from yt_dlp.extractor.common import InfoExtractor
    real = server.yt_dlp.YoutubeDL

    sets = {
        "rich": [
            {"format_id": "137", "url": base + "/v1080.mp4", "ext": "mp4",
             "protocol": "http", "vcodec": "avc1.4d401f", "acodec": "none",
             "height": 1080, "width": 1920, "tbr": 2000},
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
    order = ["rich", "no-high-res", "no-audio-only", "short"]

    class ShapeIE(InfoExtractor):
        _VALID_URL = r"https?://shapes\.example\.com/(?:watch|playlist)/(?P<id>[\w-]+)"
        IE_NAME = "shapes"

        def _real_extract(self, url):
            video_id = self._match_id(url)
            if "/playlist/" in url:
                return {
                    "_type": "playlist",
                    "id": video_id,
                    "title": "Four shapes",
                    "entries": [
                        {"_type": "url", "url": f"https://shapes.example.com/watch/{name}",
                         "id": name, "title": name.title()}
                        for name in order
                    ],
                }
            return {"id": video_id, "title": video_id.title(),
                    "extractor_key": "Shapes", "formats": sets[video_id]}

    class ShapeYDL(real):
        def __init__(self, params=None, auto_init=True):
            super().__init__(params, auto_init="no_verbose_header")
            if hasattr(self, "_ies"):
                self._ies.clear()
            self.add_info_extractor(ShapeIE())

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", ShapeYDL)


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
         "-show_format", str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(out.stdout)


def wait_for_batch(client, batch_id, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        batches = client.get("/playlist/batches", headers=AUTH).json()["batches"]
        batch = next((b for b in batches if b["id"] == batch_id), None)
        if batch and batch["state"] in ("finished", "cancelled"):
            return batch
        time.sleep(0.3)
    raise AssertionError("batch did not finish")


def report(files):
    rows = []
    for path in sorted(files):
        info = probe(path)
        kinds = {s["codec_type"] for s in info["streams"]}
        video = next((s for s in info["streams"] if s["codec_type"] == "video"), {})
        rows.append({
            "file": path.name,
            "bytes": path.stat().st_size,
            "duration_s": round(float(info["format"].get("duration") or 0), 2),
            "streams": "+".join(sorted(kinds)),
            "height": video.get("height"),
        })
    return rows


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(not (__import__("shutil").which("ffmpeg") and __import__("shutil").which("ffprobe")),
                    reason="ffmpeg/ffprobe needed")
def test_a_real_video_batch_end_to_end(engine):
    with TestClient(server.app) as client:
        res = client.post("/link/playlist/start", headers=AUTH, json={
            "url": VIDEO_URL, "kind": "video", "format_id": "137+bestaudio",
            "format_spec": {"height": 1080, "has_audio": False}, "cookies": 0,
        })
        assert res.status_code == 200, res.text
        batch = wait_for_batch(client, res.json()["batch_id"])

    assert batch["stats"]["failed"] == 0, [
        (e["title"], e["error"]) for e in batch["entries"] if e["status"] != "done"
    ]
    files = sorted((engine / "out" / "Four shapes").iterdir())
    rows = report(files)
    print(json.dumps(rows, indent=1))
    assert len(rows) == 4
    heights = {}
    for row in rows:
        assert row["bytes"] > 1000, row
        assert "video" in row["streams"] and "audio" in row["streams"], row
        assert row["duration_s"] > 0.3, row
        heights[row["file"].split(" - ", 1)[1].rsplit(".", 1)[0].lower()] = row["height"]
    assert heights == {"rich": 1080, "no-high-res": 360, "no-audio-only": 360, "short": 240}, heights


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(not (__import__("shutil").which("ffmpeg") and __import__("shutil").which("ffprobe")),
                    reason="ffmpeg/ffprobe needed")
def test_a_real_audio_batch_end_to_end(engine):
    with TestClient(server.app) as client:
        res = client.post("/link/playlist/start", headers=AUTH, json={
            "url": VIDEO_URL, "kind": "audio", "format_id": "140",
            "format_spec": {"abr": 128}, "cookies": 0,
        })
        assert res.status_code == 200, res.text
        batch = wait_for_batch(client, res.json()["batch_id"])

    assert batch["stats"]["failed"] == 0, [
        (e["title"], e["error"]) for e in batch["entries"] if e["status"] != "done"
    ]
    files = sorted((engine / "out" / "Four shapes").iterdir())
    rows = report(files)
    print(json.dumps(rows, indent=1))
    assert len(rows) == 4
    for row in rows:
        assert row["file"].endswith(".m4a"), row
        assert row["streams"] == "audio", row
        assert row["bytes"] > 1000 and row["duration_s"] > 0.3, row


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(not (__import__("shutil").which("ffmpeg") and __import__("shutil").which("ffprobe")),
                    reason="ffmpeg/ffprobe needed")
def test_a_real_range_batch_end_to_end(engine):
    """from/to: entries 2 and 3 only, and nothing else on disk."""
    with TestClient(server.app) as client:
        res = client.post("/link/playlist/start", headers=AUTH, json={
            "url": VIDEO_URL, "kind": "video", "format_id": "134+bestaudio",
            "format_spec": {"height": 720}, "start": 2, "end": 3, "cookies": 0,
        })
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 2, body
        batch = wait_for_batch(client, body["batch_id"])

    assert batch["stats"]["failed"] == 0, [
        (e["title"], e["error"]) for e in batch["entries"] if e["status"] != "done"
    ]
    files = sorted((engine / "out" / "Four shapes").iterdir())
    rows = report(files)
    print(json.dumps(rows, indent=1))
    assert len(rows) == 2, rows
    assert [row["file"].split(" - ", 1)[1].rsplit(".", 1)[0].lower() for row in rows] == [
        "no-high-res", "no-audio-only",
    ]
    for row in rows:
        assert row["bytes"] > 1000 and row["duration_s"] > 0.3, row
        assert "video" in row["streams"] and "audio" in row["streams"], row
