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


def test_a_failed_version_keeps_its_state_when_the_check_runs_again(settings, monkeypatch):
    engine_updates.write_state({
        "pending_install": "2026.12.12",
        "last_result": "install_failed",
        "last_error": {"message": "pip said no"},
        "last_install_attempt": engine_updates.time.time(),
    })
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.12")
    result = engine_updates.check_and_update(force=True)
    state = read_state(settings)
    assert result["status"] == "available"
    assert result["ask_restart"] is False
    assert state["last_result"] == "install_failed"
    assert state["last_error"]["message"] == "pip said no"


def test_a_different_release_resets_the_failed_state(settings, monkeypatch):
    engine_updates.write_state({
        "pending_install": "2026.12.12",
        "last_result": "install_failed",
        "last_error": {"message": "pip said no"},
        "last_install_attempt": engine_updates.time.time(),
    })
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.20")
    result = engine_updates.check_and_update(force=True)
    state = read_state(settings)
    assert result["status"] == "available"
    assert result["ask_restart"] is True
    assert state["pending_install"] == "2026.12.20"
    assert state["last_result"] == "available"
    assert state["last_error"] is None


def test_an_up_to_date_engine_installs_nothing(monkeypatch, settings):
    calls = []
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.6")
    monkeypatch.setattr(engine_updates, "install", lambda *a, **k: calls.append("install") or (True, ""))

    result = engine_updates.check_and_update()
    assert result["status"] == "up-to-date"
    assert calls == []
    assert read_state(settings)["last_result"] == "up-to-date"


def test_a_newer_release_is_recorded_not_installed(monkeypatch, settings):
    """The check records the release; the install belongs to the restart.

    Installing into the venv of a running engine is the defect the review
    found, so the check must not touch the installed downloader at all.
    """
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.6")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: pytest.fail("the check installs nothing"))
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: pytest.fail("the check backs nothing up"))

    result = engine_updates.check_and_update()
    assert result == {"status": "available", "current": "2026.10.26", "to": "2026.12.6", "ask_restart": True}
    state = read_state(settings)
    assert state["pending_install"] == "2026.12.6"
    assert state["pending_restart"] is True
    assert state["last_result"] == "available"
    log = (settings / engine_updates.LOG_FILE_NAME).read_text(encoding="utf-8")
    assert "2026.12.6 is available" in log


def test_a_release_that_fails_its_check_is_undone_at_restart_time(monkeypatch, settings):
    """A bad release is rolled back by the restart sequence, not by the check."""
    restored = []
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: settings / "backup")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: (True, ""))
    monkeypatch.setattr(engine_updates, "verify", lambda v, **k: (False, "it reports 2026.10.26 instead of 2026.12.6"))
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: restored.append(v) or "2026.10.26")
    engine_updates.write_state({"pending_install": "2026.12.6"})

    result = engine_updates.apply_pending_install()
    assert result["status"] == "install_failed"
    assert restored == ["2026.10.26"], "the saved copy is put back"
    state = read_state(settings)
    assert state["last_result"] == "install_failed"
    assert state["pending_restart"] is True, "it still restarts, on the old version"
    # The popup has to say why, so the reason is kept, not only logged.
    assert "2026.10.26 instead of 2026.12.6" in state["last_error"]["message"]
    assert state["last_error"]["stage"] == "verify"
    summary = engine_updates.state_summary()
    assert summary["last_error"] == state["last_error"]["message"]


def test_no_backup_means_nothing_is_installed(monkeypatch, settings):
    engine_updates.write_state({"pending_install": "2026.12.6"})
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: None)
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: pytest.fail("must not install without a backup"))

    result = engine_updates.apply_pending_install()
    assert result["status"] == "install_failed"
    state = read_state(settings)
    assert state["last_result"] == "install_failed"
    assert "could not be saved" in state["last_error"]["message"]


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
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: (True, ""))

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


# ── the two bugs the review found ────────────────────────────────────────


class _FakeRun:
    def __init__(self, stdout, returncode=0):
        self.stdout = stdout
        self.stderr = ""
        self.returncode = returncode


def test_verify_compares_versions_not_strings(monkeypatch, settings):
    """PyPI says 2026.12.6, the module says 2026.12.06: the same release.

    Comparing the strings made every single-digit month or day look broken, so
    a good install was rolled straight back.
    """
    monkeypatch.setattr(
        engine_updates.subprocess, "run", lambda *a, **k: _FakeRun("2026.12.06\n")
    )
    assert engine_updates.verify("2026.12.6")[0] is True
    assert engine_updates.verify("2026.12.06")[0] is True


def test_verify_still_rejects_a_different_release(monkeypatch, settings):
    monkeypatch.setattr(
        engine_updates.subprocess, "run", lambda *a, **k: _FakeRun("2026.10.26\n")
    )
    assert engine_updates.verify("2026.12.6")[0] is False


def test_verify_rejects_a_failed_import(monkeypatch, settings):
    monkeypatch.setattr(
        engine_updates.subprocess, "run", lambda *a, **k: _FakeRun("", returncode=1)
    )
    assert engine_updates.verify("2026.12.6")[0] is False


def _fake_site_packages(tmp_path, package_version="2026.10.26", info_version="2026.10.26"):
    site = tmp_path / "site-packages"
    package = site / "yt_dlp"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("version = '1'\n", encoding="utf-8")
    info = site / f"yt_dlp-{info_version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Version: {info_version}\n", encoding="utf-8")
    return site, package, info


def test_the_backup_carries_the_metadata_too(tmp_path, monkeypatch):
    site, package, info = _fake_site_packages(tmp_path)
    monkeypatch.setattr(engine_updates, "package_dir", lambda: package)
    assert engine_updates.save_backup("2026.10.26")
    saved = engine_updates.dist_info_backup_path("2026.10.26")
    assert (saved / info.name / "METADATA").is_file(), "the dist-info is saved with the package"


def test_a_rollback_restores_the_metadata_the_review_flagged(tmp_path, monkeypatch):
    """Restoring only yt_dlp/ left the metadata claiming the new version, so
    /ping lied and the next check thought it was up to date and never retried."""
    site, package, info = _fake_site_packages(tmp_path)
    monkeypatch.setattr(engine_updates, "package_dir", lambda: package)
    engine_updates.save_backup("2026.10.26")

    # A newer release is installed: new files, new metadata.
    (package / "__init__.py").write_text("version = '2'\n", encoding="utf-8")
    info.rename(site / "yt_dlp-2026.12.6.dist-info")
    (site / "yt_dlp-2026.12.6.dist-info" / "METADATA").write_text(
        "Version: 2026.12.6\n", encoding="utf-8"
    )

    restored = engine_updates.restore_backup("2026.10.26")
    assert restored == "2026.10.26"
    assert (package / "__init__.py").read_text(encoding="utf-8") == "version = '1'\n"
    assert (
        site / "yt_dlp-2026.10.26.dist-info" / "METADATA"
    ).read_text(encoding="utf-8") == "Version: 2026.10.26\n"
    assert not (site / "yt_dlp-2026.12.6.dist-info").exists(), (
        "the new metadata is gone, not left behind"
    )


def test_a_rollback_without_saved_metadata_asks_pip(tmp_path, monkeypatch):
    site, package, info = _fake_site_packages(tmp_path)
    monkeypatch.setattr(engine_updates, "package_dir", lambda: package)
    engine_updates.save_backup("2026.10.26")
    import shutil as _shutil

    _shutil.rmtree(engine_updates.dist_info_backup_path("2026.10.26"))

    asked = []
    monkeypatch.setattr(
        engine_updates,
        "reinstall_metadata",
        lambda version, **k: asked.append(version) or True,
    )
    engine_updates.restore_backup("2026.10.26")
    for _ in range(100):
        if asked:
            break
        engine_updates.time.sleep(0.02)
    assert asked == ["2026.10.26"], "pip is asked to rewrite the record"


# ── the popup must stop saying "restart to finish the update" ────────────


def test_a_restart_on_the_new_version_finishes_the_update(monkeypatch, settings):
    engine_updates.write_state({
        "current": "2026.12.6", "previous": "2026.10.26",
        "pending_restart": True, "last_result": "updated",
    })
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.06")
    assert engine_updates.clear_pending_restart_on_start() is True
    state = read_state(settings)
    assert state["pending_restart"] is False
    assert state["restarted_at"]


def test_a_restart_on_the_old_version_leaves_the_flag(monkeypatch, settings):
    engine_updates.write_state({
        "current": "2026.12.6", "previous": "2026.10.26",
        "pending_restart": True, "last_result": "updated",
    })
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")
    assert engine_updates.clear_pending_restart_on_start() is False
    assert read_state(settings)["pending_restart"] is True


def test_nothing_to_clear_when_no_update_is_pending(monkeypatch, settings):
    engine_updates.write_state({"current": "2026.12.6", "pending_restart": False})
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    assert engine_updates.clear_pending_restart_on_start() is False


# ── the footer, seen from the popup's side (a real engine start) ──────────


def test_the_footer_stops_saying_restart_after_a_real_engine_start(
    monkeypatch, settings, tmp_path
):
    """State on disk → engine start → /ping. This is the whole path the popup
    reads its footer from, not just the function underneath it."""
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    engine_updates.write_state({
        "current": "2026.12.6", "previous": "2026.10.26",
        "pending_restart": True, "last_result": "updated",
    })
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")

    with TestClient(server.app) as c:          # runs the lifespan
        body = c.get("/ping").json()

    assert body["ytdlp_update"]["pending_restart"] is False
    assert read_state(settings)["pending_restart"] is False


def test_the_footer_stays_while_the_engine_is_still_the_old_version(
    monkeypatch, settings, tmp_path
):
    """An engine process started before the update finished: the files say the
    new version, this process is running the old one, so the note is true."""
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "STATE_DIR", tmp_path / "state")
    engine_updates.write_state({
        "current": "2026.12.6", "previous": "2026.10.26",
        "pending_restart": True, "last_result": "updated",
    })
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.10.26")

    with TestClient(server.app) as c:
        body = c.get("/ping").json()

    assert body["ytdlp_update"]["pending_restart"] is True
    assert read_state(settings)["pending_restart"] is True


def test_a_rollback_does_not_leave_the_footer_asking_for_a_restart(
    monkeypatch, settings
):
    now = engine_updates.time.time()
    engine_updates.write_state({
        "current": "2026.12.6", "previous": "2026.10.26", "updated_at": now,
        "last_result": "updated", "pending_restart": True,
    })
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: v)
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: (True, ""))

    engine_updates.note_extraction_failure("dQw4w9WgXcQ")
    state = read_state(settings)
    assert state["last_result"] == "rolled_back"
    assert state["pending_restart"] is False, (
        "the running version is the restored one: nothing is left to finish"
    )
