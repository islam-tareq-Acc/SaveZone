"""Download failures at runtime: two at once, a cancel before it starts, a full
disk, and a save folder that changes between downloads.

The download pipeline runs for real against a local HTTP server; only the
extractor is faked, so the file writing, the state machine and the error text
are the production ones.
"""
import threading
import time

import pytest

import server

from .test_link_download import env, fake_site, patch_link_ydl  # noqa: F401  (fixtures)

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
URL = "https://clips.example.com/watch/abc"


def wait_for_state(dl_id, states=("finished", "error", "cancelled"), timeout=20):
    deadline = time.monotonic() + timeout
    entry = None
    while time.monotonic() < deadline:
        entry = server.ACTIVE_DOWNLOADS.get(dl_id)
        if entry and entry.get("state") in states:
            return entry
        time.sleep(0.05)
    return entry or {}


def test_two_downloads_at_once_both_finish(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    first, _ = server.begin_download_entry("link_a", "main", "one.wav", source_url=URL)
    second, _ = server.begin_download_entry("link_b", "main", "two.wav", source_url=URL)

    threads = [
        threading.Thread(target=server.run_single_download, args=(first, "link_a", "main", "one.wav"), kwargs={"source_url": URL}),
        threading.Thread(target=server.run_single_download, args=(second, "link_b", "main", "two.wav"), kwargs={"source_url": URL}),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert wait_for_state(first)["state"] == "finished"
    assert wait_for_state(second)["state"] == "finished"
    assert (env / "dl" / "one.wav").exists()
    assert (env / "dl" / "two.wav").exists()


def test_cancel_before_it_starts_leaves_no_file(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    dl_id, _ = server.begin_download_entry("link_c", "main", "cancelled.wav", source_url=URL)
    server.ACTIVE_DOWNLOADS[dl_id]["action"] = "cancelled"
    server.run_single_download(dl_id, "link_c", "main", "cancelled.wav", source_url=URL)
    assert server.ACTIVE_DOWNLOADS[dl_id]["state"] == "cancelled"
    assert not (env / "dl" / "cancelled.wav").exists()


def test_a_full_disk_is_reported_in_plain_english(env, monkeypatch, fake_site):
    class FullDisk:
        def __init__(self, params=None, auto_init=True):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def download(self, urls):
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FullDisk)
    dl_id, _ = server.begin_download_entry("link_d", "main", "full.wav", source_url=URL)
    server.run_single_download(dl_id, "link_d", "main", "full.wav", source_url=URL)
    entry = server.ACTIVE_DOWNLOADS[dl_id]
    assert entry["state"] == "error"
    assert entry["error"] == "The save folder is full. Free some space and try again."


def test_a_new_save_folder_applies_to_the_next_download(env, monkeypatch, fake_site):
    patch_link_ydl(monkeypatch, fake_site)
    first, _ = server.begin_download_entry("link_e", "main", "before.wav", source_url=URL)
    server.run_single_download(first, "link_e", "main", "before.wav", source_url=URL)
    assert (env / "dl" / "before.wav").exists()

    new_folder = env / "dl2"
    new_folder.mkdir()
    monkeypatch.setattr(server, "SAVE_PATH", new_folder)

    second, _ = server.begin_download_entry("link_f", "main", "after.wav", source_url=URL)
    server.run_single_download(second, "link_f", "main", "after.wav", source_url=URL)
    assert (new_folder / "after.wav").exists()
    assert not (env / "dl" / "after.wav").exists()


def test_download_status_prunes_old_history_instead_of_growing(env, monkeypatch):
    from fastapi.testclient import TestClient
    server.ACTIVE_DOWNLOADS.clear()
    for index in range(30):
        server.ACTIVE_DOWNLOADS[f"old{index}"] = {
            "id": f"old{index}", "state": "finished", "completedTime": index, "title": "t",
        }
    with TestClient(server.app) as client:
        body = client.get("/downloads/status", headers=AUTH).json()
    assert len(body["downloads"]) <= 21, "history is capped"
