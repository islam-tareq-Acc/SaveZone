"""The engine's side of the download chime.

The extension holds /downloads/watch open so it can hear about a download
finishing while its popup is closed. The watermark is what stops one
completion from ringing twice.
"""
import time

import pytest
from fastapi.testclient import TestClient

import server

H = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


@pytest.fixture
def client():
    return TestClient(server.app)


@pytest.fixture(autouse=True)
def clean_downloads():
    with server._downloads_lock:
        server.ACTIVE_DOWNLOADS.clear()
    yield
    with server._downloads_lock:
        server.ACTIVE_DOWNLOADS.clear()


def add_download(dl_id: str, state: str, completed: float = 0.0) -> None:
    with server._downloads_lock:
        server.ACTIVE_DOWNLOADS[dl_id] = {
            "id": dl_id,
            "name": f"{dl_id}.m4a",
            "state": state,
            "completedTime": completed,
        }


def test_a_finished_download_is_reported_once(client):
    now = time.time()
    add_download("dl-1", "finished", now)

    first = client.get("/downloads/watch", params={"since": now - 5, "timeout": 2}, headers=H).json()
    assert [item["id"] for item in first["finished"]] == ["dl-1"]
    assert first["active"] == 0
    assert first["timeout"] is False

    # The caller sends back the watermark it was given: the same completion is
    # not reported again.
    second = client.get(
        "/downloads/watch", params={"since": first["now"], "timeout": 1}, headers=H
    ).json()
    assert second["finished"] == []
    assert second["timeout"] is True


def test_an_active_download_keeps_the_call_open_and_is_counted(client):
    add_download("dl-2", "downloading")
    started = time.time()
    body = client.get("/downloads/watch", params={"since": started, "timeout": 1}, headers=H).json()
    assert body["finished"] == []
    assert body["active"] == 1
    assert time.time() - started >= 0.5, "the call waits instead of answering at once"


def test_a_completion_before_the_watermark_is_not_reported(client):
    now = time.time()
    add_download("dl-old", "finished", now - 600)
    body = client.get("/downloads/watch", params={"since": now - 1, "timeout": 1}, headers=H).json()
    assert body["finished"] == [], "history does not ring"


def test_watch_requires_the_token(client):
    assert client.get("/downloads/watch", params={"timeout": 1}).status_code == 401
