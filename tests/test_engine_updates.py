"""The downloader keeps itself current, and undoes a release that breaks.

Every test here runs against a fake PyPI and a fake pip: no network, no
install, no touching the real yt-dlp.
"""
import json

import pytest
from fastapi.testclient import TestClient

import engine_updates
import server


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def client():
    return TestClient(server.app)


def read_state(settings_dir):
    path = settings_dir / engine_updates.STATE_FILE_NAME
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def test_version_ordering():
    assert engine_updates.parse_version("2026.12.6") == (2026, 12, 6)
    assert engine_updates.parse_version("2026.9.1") == (2026, 9, 1)
    assert engine_updates.parse_version("dev-build") == ()
    assert engine_updates.is_newer("2026.12.6", "2026.10.26")
    assert engine_updates.is_newer("2026.10.1", "2026.9.30")
    assert not engine_updates.is_newer("2026.10.26", "2026.10.26")
    assert not engine_updates.is_newer("2026.10.26", "2026.12.6")
    assert not engine_updates.is_newer(None, "2026.12.6")


def test_an_up_to_date_engine_installs_nothing(monkeypatch, settings):
    calls = []
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.6")
    monkeypatch.setattr(engine_updates, "install", lambda *a, **k: calls.append("install") or True)

    result = engine_updates.check_and_update()
    assert result["status"] == "up-to-date"
    assert calls == []
    assert read_state(settings)["last_result"] == "up-to-date"


def test_a_newer_release_is_installed_and_verified(monkeypatch, settings):
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.6")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: settings / "backup")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: True)
    monkeypatch.setattr(engine_updates, "verify", lambda v, **k: True)

    result = engine_updates.check_and_update()
    assert result == {"status": "updated", "from": "2026.10.26", "to": "2026.12.6"}
    state = read_state(settings)
    assert state["current"] == "2026.12.6"
    assert state["previous"] == "2026.10.26"
    assert state["pending_restart"] is True
    assert state["history"][-1]["result"] == "updated"
    log = (settings / engine_updates.LOG_FILE_NAME).read_text(encoding="utf-8")
    assert "2026.10.26 -> 2026.12.6" in log


def test_a_release_that_fails_its_check_is_undone(monkeypatch, settings):
    restored = []
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.6")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: settings / "backup")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: True)
    monkeypatch.setattr(engine_updates, "verify", lambda v, **k: False)
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: restored.append(v) or "2026.10.26")

    result = engine_updates.check_and_update()
    assert result["status"] == "rolled_back"
    assert restored == ["2026.10.26"], "the saved copy is put back"
    state = read_state(settings)
    assert state["pending_restart"] is False
    assert state["last_result"] == "rolled_back"


def test_no_backup_means_no_update(monkeypatch, settings):
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.6")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: None)
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: pytest.fail("must not install without a backup"))

    result = engine_updates.check_and_update()
    assert result["status"] == "failed"
    assert read_state(settings)["last_result"] == "no-backup"


def test_the_check_is_not_repeated_on_every_start(monkeypatch, settings):
    engine_updates.write_state({"last_check": engine_updates.time.time()})
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: pytest.fail("must not check again"))
    assert engine_updates.check_and_update()["status"] == "skipped"


def test_extraction_failure_rolls_back_a_recent_update(monkeypatch, settings):
    now = engine_updates.time.time()
    engine_updates.write_state({
        "current": "2026.12.6", "previous": "2026.10.26", "updated_at": now,
        "last_result": "updated",
    })
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: v)
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: True)

    assert engine_updates.note_extraction_failure("dQw4w9WgXcQ") == "2026.10.26"
    state = read_state(settings)
    assert state["current"] == "2026.10.26"
    assert state["last_result"] == "rolled_back"
    assert state["history"][-1]["video"] == "dQw4w9WgXcQ"


def test_extraction_failure_does_not_roll_back_twice(monkeypatch, settings):
    engine_updates.write_state({
        "current": "2026.10.26", "previous": None, "updated_at": engine_updates.time.time(),
        "last_result": "rolled_back",
    })
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: pytest.fail("nothing to restore"))
    assert engine_updates.note_extraction_failure("x") is None


def test_extraction_failure_does_not_roll_back_an_old_update(monkeypatch, settings):
    long_ago = engine_updates.time.time() - engine_updates.ROLLBACK_WINDOW_SECONDS - 60
    engine_updates.write_state({
        "current": "2026.12.6", "previous": "2026.10.26", "updated_at": long_ago,
        "last_result": "updated",
    })
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: pytest.fail("outside the window"))
    assert engine_updates.note_extraction_failure("x") is None


def test_ping_reports_the_updater_state(client):
    body = client.get("/ping").json()
    assert "ytdlp_update" in body
    assert set(body["ytdlp_update"]) >= {"installed", "pending_restart", "last_result"}


def test_the_newest_release_this_python_can_install():
    payload = {
        "info": {"version": "2026.12.6", "requires_python": ">=3.11"},
        "releases": {
            "2026.12.6": [{"requires_python": ">=3.11"}],
            "2026.10.26": [{"requires_python": ">=3.11"}],
            "2026.10.21": [{"requires_python": ">=3.10"}],
            "2026.12.6.3813.dev0": [{"requires_python": ">=3.11"}],
        },
    }
    assert engine_updates.newest_compatible(payload, (3, 11)) == "2026.12.6"
    assert engine_updates.newest_compatible(payload, (3, 10)) == "2026.10.21"
    assert engine_updates.newest_compatible(payload, (3, 12)) == "2026.12.6"


def test_a_release_python_cannot_install_is_not_chosen(monkeypatch, settings):
    """The 3.10 case: PyPI's newest release needs 3.11, so pick the older one."""
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.21")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.10.21")
    result = engine_updates.check_and_update()
    assert result["status"] == "up-to-date"


def test_restore_overwrites_a_directory_it_cannot_delete(tmp_path, monkeypatch):
    """A system site-packages cannot be removed, but it can be overwritten."""
    package = tmp_path / "site" / "yt_dlp"
    package.mkdir(parents=True)
    (package / "version.py").write_text("new", encoding="utf-8")
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / "version.py").write_text("old", encoding="utf-8")

    monkeypatch.setattr(engine_updates, "package_dir", lambda: package)
    monkeypatch.setattr(engine_updates, "backup_path", lambda version=None: backup)
    monkeypatch.setattr(engine_updates, "read_state", lambda: {"previous": "2026.10.21"})
    # rmtree cannot remove it (a system site-packages); the copy must still land.
    monkeypatch.setattr(engine_updates.shutil, "rmtree", lambda *a, **k: None)

    assert engine_updates.restore_backup() == "2026.10.21"
    assert (package / "version.py").read_text(encoding="utf-8") == "old"
