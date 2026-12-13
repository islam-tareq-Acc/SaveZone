"""Every runtime failure the engine can hit, and what the user is told.

Each case is a real class of failure: a yt-dlp refusal, a save folder it cannot
write, a name collision, an Arabic folder with spaces, a download that no longer
exists. None of them may reach the popup as raw yt-dlp jargon or a 500.
"""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
import yt_dlp

import server

H = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
VIDEO = "BNymYygdPZM"


@pytest.fixture
def client():
    return TestClient(server.app)


@pytest.fixture
def save_dir(tmp_path, monkeypatch):
    folder = tmp_path / "downloads"
    folder.mkdir()
    monkeypatch.setattr(server, "SAVE_PATH", folder)
    return folder


def make_ydl(exception):
    class Boom:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, *args, **kwargs):
            raise exception

    return Boom


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("ERROR: [youtube] X: Requested format is not available", "This video does not offer that format. Pick another quality."),
        ("ERROR: [youtube] X: Video unavailable", "This video is unavailable."),
        ("ERROR: [youtube] X: Private video. Sign in if you've been granted access", "This video is private."),
        ("ERROR: [youtube] X: Sign in to confirm your age. This video may be inappropriate", "This video is age-restricted and cannot be downloaded."),
        ("ERROR: [youtube] X: The uploader has not made this video available in your country", "This video is not available in your region."),
        ("ERROR: [youtube] X: Join this channel to get access to members-only content", "This video is for channel members only."),
        ("ERROR: [youtube] X: No video formats found", "This video has no downloadable formats."),
        ("ERROR: unable to download video data: HTTP Error 403: Forbidden", "The site refused the download (HTTP 403). Try again later."),
        ("ERROR: HTTP Error 429: Too Many Requests", "The site is limiting downloads right now (HTTP 429). Try again later."),
        ("ERROR: [Errno 28] No space left on device", "The save folder is full. Free some space and try again."),
        ("ERROR: unable to open for writing: [Errno 13] Permission denied", "SaveZone cannot write to the save folder. Choose another folder."),
        ("ERROR: [Errno 36] File name too long", "The file name would be too long for Windows. Pick a shorter title."),
        ("ERROR: Unsupported URL: https://example.invalid/x", "This link is not supported."),
        ("ERROR: Unable to download webpage: <urlopen error [Errno 111] Connection refused>", "The site could not be reached. Check your connection and try again."),
        ("ERROR: The read operation timed out", "The site took too long to answer. Try again."),
    ],
)
def test_every_known_failure_class_gets_a_clear_message(raw, expected):
    assert server.public_download_error(Exception(raw)) == expected


def test_unknown_failure_keeps_the_text_but_drops_ytdlp_jargon():
    text = server.public_download_error(Exception("ERROR: [youtube] BNymYygdPZM: something new broke"))
    assert text == "something new broke"
    assert "ERROR:" not in text and "[" not in text


def test_empty_failure_still_says_something():
    """An empty failure becomes the generic code the popup turns into a sentence."""
    assert server.public_download_error(Exception("   ")) == server.UNKNOWN_ERROR


def test_adult_block_code_never_reaches_the_user():
    assert server.public_download_error(Exception(server.ADULT_BLOCKED)) == "This link is not allowed."


def test_formats_endpoint_returns_the_clear_message(client, monkeypatch):
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", make_ydl(yt_dlp.utils.DownloadError("ERROR: [youtube] X: Video unavailable")))
    response = client.get(f"/formats/{VIDEO}", headers=H)
    assert response.status_code == 400
    assert response.json()["detail"] == "This video is unavailable."


def test_formats_endpoint_never_answers_500(client, monkeypatch):
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", make_ydl(RuntimeError("unexpected")))
    response = client.get(f"/formats/{VIDEO}", headers=H)
    assert response.status_code == 400
    assert response.json()["detail"]


def test_stream_endpoint_returns_the_clear_message(client, monkeypatch):
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", make_ydl(yt_dlp.utils.DownloadError("ERROR: [youtube] X: Private video")))
    server._stream_url_cache.clear()
    response = client.get(f"/stream/{VIDEO}", headers=H)
    assert response.status_code == 400
    assert response.json()["detail"].endswith("This video is private.")


def test_missing_auth_is_401_not_a_crash(client):
    assert client.get(f"/formats/{VIDEO}").status_code == 401


def test_save_path_accepts_an_arabic_folder_with_spaces(client, tmp_path, monkeypatch):
    folder = tmp_path / "مجلد التحميل الجديد"
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    # This endpoint persists the folder. Without this, running the suite
    # overwrote the real settings file and the engine started saving into a
    # pytest temp directory that is deleted afterwards.
    monkeypatch.setattr(server, "persist_save_path", lambda path: None)
    response = client.post("/settings/save_path", headers=H, json={"path": str(folder)})
    body = response.json()
    assert body["status"] == "ok", body
    assert folder.is_dir()


def test_save_path_reports_an_unwritable_folder(client, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    monkeypatch.setattr(server, "persist_save_path", lambda path: None)
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        response = client.post("/settings/save_path", headers=H, json={"path": str(locked / "child")})
        body = response.json()
        assert body["status"] == "error"
        assert body["message"].startswith("Invalid path:")
    finally:
        locked.chmod(0o700)


def test_save_path_rejects_a_file(client, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SAVE_PATH", tmp_path)
    target = tmp_path / "not_a_folder.txt"
    target.write_text("x", encoding="utf-8")
    body = client.post("/settings/save_path", headers=H, json={"path": str(target)}).json()
    assert body["status"] == "error"


def test_collision_gets_a_numbered_name(client, save_dir):
    (save_dir / "song.m4a").write_bytes(b"x")
    first = client.get("/check_file_exists", headers=H, params={"filename": "song.m4a"}).json()
    assert first == {"exists": True, "new_filename": "song_old1.m4a"}
    (save_dir / "song_old1.m4a").write_bytes(b"x")
    second = client.get("/check_file_exists", headers=H, params={"filename": "song.m4a"}).json()
    assert second["new_filename"] == "song_old2.m4a"


def test_traversal_filename_is_refused(client, save_dir):
    response = client.get("/check_file_exists", headers=H, params={"filename": "../../evil.mp4"})
    assert response.status_code == 400
    assert "directories" in response.json()["detail"]


def test_download_options_stay_windows_safe():
    opts = server.get_ydl_common_opts()
    assert opts["trim_file_name"] == 150
    assert "windowsfilenames" in opts
    assert opts["retries"] == 3 and opts["socket_timeout"] == 20


def test_cancelling_a_download_that_is_gone_is_a_clear_400(client):
    response = client.get("/downloads/nope/cancel", headers=H)
    assert response.status_code == 400
    assert response.json()["detail"] == "Not found"


def test_pausing_and_resuming_a_download_that_is_gone_is_a_clear_400(client):
    assert client.get("/downloads/nope/pause", headers=H).status_code == 400
    assert client.get("/downloads/nope/resume", headers=H).status_code == 400


def test_playlist_info_for_a_bad_id_is_a_clear_400(client, monkeypatch):
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", make_ydl(yt_dlp.utils.DownloadError("ERROR: [youtube] X: Video unavailable")))
    response = client.get("/playlist/info", headers=H, params={"playlist_id": "PLbad"})
    assert response.status_code in (400, 404)
    assert response.json().get("detail")
