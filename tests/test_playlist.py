"""Unit tests for the playlist batch download machinery in server.py.

These call the endpoint functions directly (asyncio.run) and monkeypatch
yt-dlp / the single-download runner — no network, no HTTP server needed.
"""

import asyncio
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402


AUTH = {"x_savezone_auth": server.API_AUTH_TOKEN}


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    server.PLAYLIST_BATCHES.clear()
    server.ACTIVE_DOWNLOADS.clear()
    # Keep tests fast: no inter-item delay.
    monkeypatch.setattr(server, "BATCH_INTER_ITEM_DELAY_S", 0)
    yield
    server.PLAYLIST_BATCHES.clear()
    server.ACTIVE_DOWNLOADS.clear()


def make_batch(playlist_id="PLtest_batch_1", entries=None, state="running"):
    entries = entries or [
        {"video_id": "aaaaaaaaa01", "title": "First", "status": "pending",
         "dl_id": None, "error": None},
        {"video_id": "aaaaaaaaa02", "title": "Second", "status": "pending",
         "dl_id": None, "error": None},
    ]
    batch = {
        "id": str(server.uuid.uuid4()),
        "playlist_id": playlist_id,
        "title": "Test Playlist",
        "kind": "audio",
        "format_id": None,
        "state": state,
        "dir": "/tmp/savezone-test-batch",
        "entries": entries,
        "stats": {"done": 0, "failed": 0, "total": len(entries)},
        "created_at": time.time(),
        "completed_at": None,
    }
    server.PLAYLIST_BATCHES[batch["id"]] = batch
    return batch


# ── Sanitizers ────────────────────────────────────────────────────────────


def test_sanitize_playlist_id_accepts_valid():
    assert server.sanitize_playlist_id("PLE8kQVoC67PzGwMMsSk3C8MvfAqcYjusF") == (
        "PLE8kQVoC67PzGwMMsSk3C8MvfAqcYjusF"
    )


@pytest.mark.parametrize("bad", ["", "abc", "has space", "x" * 101, "bad/id"])
def test_sanitize_playlist_id_rejects_invalid(bad):
    with pytest.raises(server.HTTPException):
        server.sanitize_playlist_id(bad)


def test_sanitize_dir_name():
    assert server.sanitize_dir_name('DB Course: Part "1"/2') == "DB Course_ Part _1__2"
    assert server.sanitize_dir_name("   ") == "Playlist"
    assert len(server.sanitize_dir_name("x" * 200)) == 80


# ── Playlist extraction (mocked yt-dlp) ───────────────────────────────────


class FakeYDL:
    info = None
    last_opts = None

    def __init__(self, opts):
        FakeYDL.last_opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, url, download=False):
        return FakeYDL.info


def test_extract_playlist_entries_returns_ordered_entries(monkeypatch):
    FakeYDL.info = {
        "_type": "playlist",
        "title": "My Lectures",
        "entries": [
            {"id": "aaaaaaaaa01", "title": "One"},
            {"id": None, "title": "deleted"},   # skipped
            {"id": "aaaaaaaaa02", "title": "Two"},
        ],
    }
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    title, entries = server.extract_playlist_entries("PLtest123")
    assert title == "My Lectures"
    assert [e["video_id"] for e in entries] == ["aaaaaaaaa01", "aaaaaaaaa02"]


def test_extract_playlist_entries_applies_range(monkeypatch):
    FakeYDL.info = {"_type": "playlist", "title": "T", "entries": []}
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    server.extract_playlist_entries("PLtest123", start=3, end=7)
    assert FakeYDL.last_opts["playlist_items"] == "3:7"


def test_extract_playlist_entries_rejects_non_playlist(monkeypatch):
    FakeYDL.info = {"_type": "video", "id": "aaaaaaaaa01"}
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    with pytest.raises(server.HTTPException):
        server.extract_playlist_entries("PLtest123")


# ── Batch worker ──────────────────────────────────────────────────────────


def test_worker_downloads_all_in_order(monkeypatch):
    batch = make_batch()
    order = []

    def fake_begin(video_id, format_id, safe_filename, output_dir=None, batch_id=None, **kwargs):
        return f"dl-{video_id}", False

    def fake_run(dl_id, video_id, format_id, safe_filename, output_dir=None, **kwargs):
        order.append(video_id)
        return "finished"

    monkeypatch.setattr(server, "begin_download_entry", fake_begin)
    monkeypatch.setattr(server, "run_single_download", fake_run)

    server.playlist_batch_worker(batch["id"])

    assert order == ["aaaaaaaaa01", "aaaaaaaaa02"]
    assert batch["state"] == "finished"
    assert batch["stats"] == {"done": 2, "failed": 0, "total": 2}
    assert all(e["status"] == "done" for e in batch["entries"])


def test_worker_continues_after_error(monkeypatch):
    batch = make_batch()

    def fake_begin(video_id, format_id, safe_filename, output_dir=None, batch_id=None, **kwargs):
        return f"dl-{video_id}", False

    def fake_run(dl_id, video_id, format_id, safe_filename, output_dir=None, **kwargs):
        if video_id == "aaaaaaaaa01":
            return "error"
        return "finished"

    monkeypatch.setattr(server, "begin_download_entry", fake_begin)
    monkeypatch.setattr(server, "run_single_download", fake_run)

    server.playlist_batch_worker(batch["id"])

    assert batch["state"] == "finished"  # one failure didn't kill the batch
    assert batch["stats"] == {"done": 1, "failed": 1, "total": 2}
    assert batch["entries"][0]["status"] == "error"
    assert batch["entries"][0]["error"]
    assert batch["entries"][1]["status"] == "done"


def test_worker_cancel_skips_remaining(monkeypatch):
    batch = make_batch()
    calls = []

    def fake_begin(video_id, format_id, safe_filename, output_dir=None, batch_id=None, **kwargs):
        return f"dl-{video_id}", False

    def fake_run(dl_id, video_id, format_id, safe_filename, output_dir=None, **kwargs):
        calls.append(video_id)
        batch["state"] = "cancelled"  # cancelled mid-download
        return "cancelled"

    monkeypatch.setattr(server, "begin_download_entry", fake_begin)
    monkeypatch.setattr(server, "run_single_download", fake_run)

    server.playlist_batch_worker(batch["id"])

    assert calls == ["aaaaaaaaa01"]          # stopped at the first video
    assert batch["entries"][0]["status"] == "cancelled"
    assert batch["entries"][1]["status"] == "skipped"
    assert batch["state"] == "cancelled"


def test_worker_waits_while_paused(monkeypatch):
    batch = make_batch()
    batch["state"] = "paused"
    ran = []

    def fake_begin(video_id, format_id, safe_filename, output_dir=None, batch_id=None, **kwargs):
        return f"dl-{video_id}", False

    def fake_run(dl_id, video_id, format_id, safe_filename, output_dir=None, **kwargs):
        ran.append(video_id)
        return "finished"

    monkeypatch.setattr(server, "begin_download_entry", fake_begin)
    monkeypatch.setattr(server, "run_single_download", fake_run)

    # Unpause from another "thread" shortly after the worker starts waiting.
    def unpauser():
        time.sleep(0.3)
        batch["state"] = "running"

    threading.Thread(target=unpauser, daemon=True).start()
    server.playlist_batch_worker(batch["id"])

    assert len(ran) == 2
    assert batch["state"] == "finished"


# ── Endpoints (called directly, no HTTP) ─────────────────────────────────


def _start(body_overrides, monkeypatch, entries=None, title="My List"):
    entries = entries if entries is not None else [
        {"video_id": f"aaaaaaaaa0{i}", "title": f"V{i}"} for i in range(1, 4)
    ]

    def fake_extract(playlist_id, start=None, end=None):
        return title, entries

    monkeypatch.setattr(server, "extract_playlist_entries", fake_extract)
    # Never run a real worker thread from these tests.
    monkeypatch.setattr(
        server.threading, "Thread",
        lambda *a, **k: type("T", (), {"start": lambda self: None, "__init__": lambda self, *a, **k: None})(),
    )
    body = server.PlaylistStartRequest(playlist_id="PLtest_start", **body_overrides)
    return asyncio.run(server.playlist_start(body=body, **AUTH))


def test_playlist_start_creates_running_batch(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    result = _start({}, monkeypatch)
    assert result["total"] == 3
    batch = server.PLAYLIST_BATCHES[result["batch_id"]]
    assert batch["state"] == "running"
    assert batch["stats"]["total"] == 3
    assert (tmp_path / "My List").exists()  # folder created


def test_playlist_start_rejects_bad_kind(monkeypatch):
    with pytest.raises(server.HTTPException) as exc:
        _start({"kind": "podcast"}, monkeypatch)
    assert exc.value.status_code == 400


def test_playlist_start_rejects_oversize(monkeypatch):
    many = [{"video_id": f"bbbbbbbbb{i:03d}", "title": f"V{i}"} for i in range(101)]
    with pytest.raises(server.HTTPException) as exc:
        _start({}, monkeypatch, entries=many)
    assert exc.value.status_code == 400


def test_playlist_start_rejects_duplicate_running(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    result = _start({}, monkeypatch)
    assert result["total"] == 3
    # Same playlist still running → 409.
    with pytest.raises(server.HTTPException) as exc:
        _start({}, monkeypatch)
    assert exc.value.status_code == 409


def test_batch_pause_resume_cancel_flow():
    batch = make_batch()

    # pause → paused
    r = asyncio.run(server.playlist_batch_pause(batch["id"], **AUTH))
    assert r["status"] == "paused"
    assert batch["state"] == "paused"

    # pause again → 400
    with pytest.raises(server.HTTPException) as exc:
        asyncio.run(server.playlist_batch_pause(batch["id"], **AUTH))
    assert exc.value.status_code == 400

    # resume → running
    r = asyncio.run(server.playlist_batch_resume(batch["id"], **AUTH))
    assert r["status"] == "running"

    # cancel → cancelled, idempotent afterwards
    r = asyncio.run(server.playlist_batch_cancel(batch["id"], **AUTH))
    assert r["status"] == "cancelled"
    r = asyncio.run(server.playlist_batch_cancel(batch["id"], **AUTH))
    assert r["status"] == "already_finished"


def test_batches_listing_prunes_old_finished():
    for i in range(server.MAX_FINISHED_BATCHES + 3):
        make_batch(playlist_id=f"PLfinished{i}", state="finished")
    keep = make_batch(playlist_id="PLkeep_active")  # running stays

    result = asyncio.run(server.playlist_batches(**AUTH))
    listed = result["batches"]
    assert len([b for b in listed if b["state"] == "finished"]) == server.MAX_FINISHED_BATCHES
    assert any(b["id"] == keep["id"] for b in listed)
    # Active batches sort first.
    assert listed[0]["state"] in ("running", "paused")
