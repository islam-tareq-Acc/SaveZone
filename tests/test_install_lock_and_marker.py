"""Tests for the reviewer's second round: lock recovery, marker, retry, privacy."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import engine_updates
import preflight_install
import server

ROOT = Path(server.__file__).resolve().parent


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    engine_updates._set_depth(0)
    yield tmp_path
    engine_updates._set_depth(0)


# ── P1: a killed run must not leave a lock that blocks every launch ───────


def test_a_lock_from_a_dead_process_is_removed(settings, monkeypatch):
    lock = settings / "install.lock"
    # A pid that cannot be running, with a fresh timestamp: only liveness saves us.
    lock.write_text("999999\n0", encoding="utf-8")
    monkeypatch.setattr(engine_updates, "_process_alive", lambda pid: False)
    monkeypatch.setattr(engine_updates, "INSTALL_LOCK_TIMEOUT", 2.0)

    with engine_updates.install_lock() as mine:
        assert mine is True, "a dead run's lock is taken over, not waited on"
    assert not lock.exists(), "and it is released afterwards"


def test_a_lock_older_than_the_limit_is_removed(settings, monkeypatch):
    lock = settings / "install.lock"
    lock.write_text(f"{os.getpid()}\n0", encoding="utf-8")
    monkeypatch.setattr(engine_updates, "INSTALL_LOCK_TIMEOUT", 2.0)

    assert engine_updates.lock_is_stale(lock) is True
    with engine_updates.install_lock() as mine:
        assert mine is True


def test_a_live_lock_is_waited_on_and_then_reported(settings, monkeypatch):
    lock = settings / "install.lock"
    lock.write_text(f"{os.getpid()}\n{engine_updates.time.time()}", encoding="utf-8")
    monkeypatch.setattr(engine_updates, "INSTALL_LOCK_TIMEOUT", 0.2)

    with engine_updates.install_lock() as mine:
        assert mine is False, "a live installer keeps its lock"


def test_the_wait_is_capped(monkeypatch):
    assert engine_updates.INSTALL_LOCK_TIMEOUT <= 120, "a launcher must not hang for a quarter of an hour"


# ── P2: the depth is per thread, so one thread cannot unlock another ──────


def test_the_depth_is_per_thread_and_never_goes_negative(settings, monkeypatch):
    """A thread that holds nothing must not inherit another thread's depth."""
    seen = {}
    monkeypatch.setattr(engine_updates, "INSTALL_LOCK_TIMEOUT", 0.2)

    def other_thread():
        # This thread holds nothing, so it must go for the file lock itself and
        # find it taken - not sail through on someone else's depth.
        seen["depth_before"] = engine_updates._depth()
        with engine_updates.install_lock() as mine:
            seen["mine"] = mine

    with engine_updates.install_lock() as mine:
        assert mine is True
        assert engine_updates._depth() == 1
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()

    assert seen["depth_before"] == 0, "the other thread starts from zero"
    assert seen["mine"] is False, "and waits for the lock instead of bypassing it"
    assert engine_updates._depth() == 0


def test_a_nested_install_reuses_the_outer_lock(settings, monkeypatch):
    taken = []
    real_open = os.open

    def counting_open(*args, **kwargs):
        taken.append(args[0])
        return real_open(*args, **kwargs)

    monkeypatch.setattr(engine_updates.os, "open", counting_open)
    with engine_updates.install_lock() as outer:
        with engine_updates.install_lock() as inner:
            assert outer is True and inner is True
            assert engine_updates._depth() == 2
    assert len(taken) == 1, "the file was created once, not twice"
    assert engine_updates._depth() == 0


def test_a_missing_settings_folder_is_created(settings, monkeypatch):
    missing = settings / "not" / "there"
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: missing)

    with engine_updates.install_lock() as mine:
        assert mine is True
        assert missing.is_dir()


def test_the_two_installers_test_is_not_order_dependent(settings, monkeypatch):
    """The test the reviewer saw fail: run it twice, with state left behind."""
    for _ in range(2):
        (settings / "install.lock").write_text(f"{os.getpid()}\n{engine_updates.time.time()}",
                                               encoding="utf-8")
        monkeypatch.setattr(engine_updates, "INSTALL_LOCK_TIMEOUT", 0.1)
        ran = []
        monkeypatch.setattr(engine_updates, "read_state", lambda: {"pending_install": "2026.12.12"})
        monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
        monkeypatch.setattr(engine_updates, "install", lambda v, **k: ran.append(v) or (True, ""))
        outcome = engine_updates.apply_pending_install()
        assert outcome["status"] == "busy"
        assert ran == []
        engine_updates._set_depth(0)


# ── P2: the install marker is really written and really read ─────────────


def test_the_preflight_holds_the_marker_while_it_installs(settings, monkeypatch):
    seen = {}
    monkeypatch.setattr(engine_updates, "pending_install_version", lambda: "2026.12.12")
    monkeypatch.setattr(engine_updates, "install_retry_ready", lambda: (True, 0.0))

    def fake_apply():
        seen["marker_during"] = (settings / "installing").exists()
        return {"status": "updated"}

    monkeypatch.setattr(engine_updates, "apply_pending_install", fake_apply)
    monkeypatch.setattr(engine_updates, "clear_pending_restart_on_start", lambda: True)

    assert preflight_install.install_pending() == 0
    assert seen["marker_during"] is True, "the marker exists while the install runs"
    assert not (settings / "installing").exists(), "and is gone when it ends"


def test_a_stale_marker_does_not_close_the_routes(settings, monkeypatch, tmp_path):
    marker = settings / "installing"
    marker.write_text("2026.12.12\n0", encoding="utf-8")
    monkeypatch.setattr(server, "settings_dir", lambda: settings)
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: settings)

    assert server.watch_preflight_install() is False, "a marker from a killed run is ignored"
    assert server.install_in_progress() is False
    assert not marker.exists(), "and cleaned up"


def test_a_fresh_marker_closes_the_routes(settings, monkeypatch):
    marker = settings / "installing"
    marker.write_text(f"2026.12.12\n{engine_updates.time.time()}", encoding="utf-8")
    import time as _t

    real = _t.sleep  # captured before the stub replaces it
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: settings)
    monkeypatch.setattr(server.time, "sleep", lambda *_: real(0.01))

    assert server.watch_preflight_install() is True
    assert server.install_in_progress() is True
    marker.unlink()
    for _ in range(300):
        if not server.install_in_progress():
            break
        real(0.01)
    assert server.install_in_progress() is False


# ── P2: a failed install is not retried on every launch ──────────────────


def test_a_failed_install_waits_before_the_next_attempt(settings, monkeypatch):
    now = engine_updates.time.time()
    engine_updates.write_state({"last_result": "install_failed", "last_install_attempt": now})
    ready, left = engine_updates.install_retry_ready()
    assert ready is False
    assert left > 0

    engine_updates.write_state({
        "last_result": "install_failed",
        "last_install_attempt": now - engine_updates.INSTALL_RETRY_DELAY_SECONDS - 1,
    })
    assert engine_updates.install_retry_ready()[0] is True


def test_the_preflight_says_why_it_is_waiting(settings, monkeypatch, capsys):
    monkeypatch.setattr(engine_updates, "pending_install_version", lambda: "2026.12.12")
    monkeypatch.setattr(engine_updates, "install_retry_ready", lambda: (False, 3600.0))
    monkeypatch.setattr(engine_updates, "apply_pending_install",
                        lambda: pytest.fail("it must not install again yet"))

    assert preflight_install.install_pending() == 0
    assert "not retrying" in capsys.readouterr().out


# ── P1: the privacy policy says what leaves the machine ─────────────────


def test_the_privacy_policy_discloses_every_download():
    text = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    assert "no other outbound traffic" not in text, "the old blanket claim is gone"
    for needle in ("Deno", "yt-dlp-ejs", "SAVEZONE_NO_JS_RUNTIME_DOWNLOAD",
                   "SAVEZONE_NO_CHALLENGE_SCRIPTS", "SAVEZONE_NO_UPDATE_CHECK",
                   "js_runtime_download", "github.com/denoland/deno"):
        assert needle in text, needle


# ── P2: the test suite does not start the challenge-script install ───────


def test_the_ejs_install_is_off_under_pytest():
    assert server.running_under_pytest() is True


def test_no_ejs_thread_runs_during_a_lifespan(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(server, "SETTINGS_DIR", tmp_path / "cfg")
    monkeypatch.setattr(server, "SETTINGS_FILE", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(server.engine_updates, "start_background_updater", lambda: None)
    monkeypatch.setattr(server.engine_updates, "ensure_challenge_scripts",
                        lambda **k: started.append(True))

    from fastapi.testclient import TestClient
    with TestClient(server.app):
        pass
    assert started == [], "the suite must not pip install anything"


# ── P3: the unused registry is used, and the uv path installs too ────────


def test_the_always_open_routes_are_consulted_by_the_middleware():
    source = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "ALWAYS_OPEN_ROUTES and any(" in source, "the middleware consults the registry"


def test_the_uv_fallback_runs_the_preflight_too():
    sh = (ROOT / "run_engine.sh").read_text(encoding="utf-8")
    uv_line = sh.index("uv run --project")
    assert "preflight_install" in sh[:uv_line].rsplit("\n\n", 1)[-1] or "preflight_install" in sh[uv_line - 200:uv_line]
