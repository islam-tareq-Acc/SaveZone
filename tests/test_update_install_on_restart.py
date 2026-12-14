"""The install happens inside the restart, never in the background.

The review found the defect this pins: pip used to run into the venv of a live
engine while yt-dlp had its extractors loaded, so a process could run an old
core against new files on disk. Now the check only records a release, and the
restart sequence installs it in a process that is about to be replaced.
"""
import json
import types

import pytest

import engine_updates


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    return tmp_path


def read_state(settings_dir):
    path = settings_dir / engine_updates.STATE_FILE_NAME
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_state(settings_dir, state):
    (settings_dir / engine_updates.STATE_FILE_NAME).write_text(json.dumps(state), encoding="utf-8")


class Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


# ── 1. the background check installs nothing ─────────────────────────────


def test_the_check_records_the_release_and_installs_nothing(monkeypatch, settings):
    calls = []
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.12")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: calls.append("backup"))
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: calls.append("install") or (True, ""))
    monkeypatch.setattr(
        engine_updates, "subprocess",
        types.SimpleNamespace(run=lambda *a, **k: calls.append("pip"), SubprocessError=Exception),
    )

    result = engine_updates.check_and_update()

    assert result["status"] == "available"
    assert result["to"] == "2026.12.12"
    assert calls == [], "nothing may be installed, backed up or pip'd while the engine runs"
    state = read_state(settings)
    assert state["pending_install"] == "2026.12.12"
    assert state["pending_restart"] is True
    assert state["last_result"] == "available"
    assert result["ask_restart"] is True, "the first sighting of a release is worth one restart"


# ── 2. the restart sequence installs, then the caller exits ──────────────


def test_the_restart_sequence_installs_the_recorded_release(monkeypatch, settings):
    order = []
    write_state(settings, {"pending_install": "2026.12.12", "pending_restart": True,
                           "last_result": "available"})
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: order.append(("backup", v)) or settings)
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: order.append(("install", v)) or (True, ""))
    monkeypatch.setattr(engine_updates, "verify", lambda v, **k: order.append(("verify", v)) or (True, ""))

    outcome = engine_updates.apply_pending_install()

    assert outcome["status"] == "updated"
    assert order == [("backup", "2026.12.6"), ("install", "2026.12.12"), ("verify", "2026.12.12")]
    state = read_state(settings)
    assert state["current"] == "2026.12.12"
    assert state["previous"] == "2026.12.6"
    assert state["last_result"] == "updated"
    assert state["pending_install"] is None
    assert state["pending_restart"] is True


def test_a_release_that_fails_its_check_is_restored_and_reported(monkeypatch, settings):
    write_state(settings, {"pending_install": "2026.12.12", "pending_restart": True})
    restored = []
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: settings)
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: (True, ""))
    monkeypatch.setattr(engine_updates, "verify", lambda v, **k: (False, "it reports 2026.12.6 instead of 2026.12.12"))
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: restored.append(v) or "2026.12.6")

    outcome = engine_updates.apply_pending_install()

    assert outcome["status"] == "install_failed"
    assert restored == ["2026.12.6"], "the working copy is put back before the restart"
    state = read_state(settings)
    assert state["last_result"] == "install_failed"
    assert "2026.12.6 instead of 2026.12.12" in state["last_error"]["message"]
    assert state["pending_restart"] is True, "it still restarts, on the old version"
    assert state["pending_install"] == "2026.12.12", "the release stays pending, so the button can retry it"
    assert engine_updates.state_summary()["last_error"], "the popup can say why"


def test_a_failed_release_does_not_restart_the_engine_again_by_itself(monkeypatch, settings):
    """One automatic attempt. After a failure the retry is the user's click."""
    write_state(settings, {"last_result": "install_failed", "last_check": 0})
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.12")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: pytest.fail("the check installs nothing"))

    result = engine_updates.check_and_update(force=True)

    assert result["status"] == "available"
    assert result["ask_restart"] is False, "an engine that restarts itself hourly over a bad release cuts playback"
    assert read_state(settings)["pending_install"] == "2026.12.12", "the button still offers the retry"


def test_nothing_recorded_means_nothing_installed(monkeypatch, settings):
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: pytest.fail("nothing to install"))
    assert engine_updates.apply_pending_install()["status"] == "nothing"


# ── 3. the pending flag only clears after a real install ─────────────────


def test_the_pending_flag_clears_only_after_a_successful_install(monkeypatch, settings):
    write_state(settings, {"pending_restart": True, "last_result": "updated", "current": "2026.12.12"})
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.12")
    assert engine_updates.clear_pending_restart_on_start() is True
    assert read_state(settings)["pending_restart"] is False


def test_a_failed_install_does_not_clear_the_pending_flag(monkeypatch, settings):
    write_state(settings, {"pending_restart": True, "last_result": "install_failed", "current": "2026.12.6"})
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    assert engine_updates.clear_pending_restart_on_start() is False
    assert read_state(settings)["pending_restart"] is True, "it is still an unfinished story"


# ── 4. one exit path: the restart request, not a second hook ─────────────


def test_the_updater_hook_only_asks_for_the_restart(monkeypatch, settings):
    """There is no install-and-exit hook any more."""
    assert not hasattr(engine_updates, "on_updated"), "the second exit path is gone"
    seen = []
    engine_updates.on_release_available = lambda result: seen.append(result)
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.12")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: pytest.fail("the check installs nothing"))
    engine_updates.on_release_available(engine_updates.check_and_update())
    assert seen and seen[0]["status"] == "available"
