"""Why an update did not stick, in words the panel can print.

He saw "updater: rolled_back" and nothing else. The updater knew more than that
(the log had it), but the popup only ever got the code. These tests pin the
reason: where it is captured, what it looks like, and that the update itself
survives a machine that cannot build the optional extras.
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


class Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def fake_subprocess(results):
    """A subprocess stub that answers with the given results in order."""
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return results.pop(0) if results else Result()

    return types.SimpleNamespace(run=run, SubprocessError=Exception), calls


# ── the install keeps going on a machine that cannot build the extras ────


def test_the_plain_wheel_is_installed_without_dependencies(monkeypatch):
    """yt-dlp itself is one pure-Python wheel with no required dependencies.

    Resolving the ``[default]`` extra pulls brotli, requests, pycryptodomex and
    websockets too; on a Python without a matching wheel or a compiler that is
    a failed install, and the whole update rolled back with it.
    """
    stub, calls = fake_subprocess([Result(stdout="pip 26.1"), Result(), Result()])
    monkeypatch.setattr(engine_updates, "subprocess", stub)

    ok, reason = engine_updates.install("2026.12.12")

    assert ok is True and reason == ""
    installs = [c for c, _ in calls if any("yt-dlp==" in part for part in c)]
    assert installs, "the release was installed"
    first = installs[0]
    assert "--no-deps" in first
    assert "yt-dlp==2026.12.12" in first
    assert not any("yt-dlp[default]" in part for part in first)


def test_a_failed_plain_wheel_falls_back_to_the_full_extra(monkeypatch):
    stub, calls = fake_subprocess([
        Result(stdout="pip 26.1"),
        Result(returncode=1, stderr="ERROR: No matching distribution found for yt-dlp==2026.12.12"),
        Result(),
        Result(),
    ])
    monkeypatch.setattr(engine_updates, "subprocess", stub)

    ok, _ = engine_updates.install("2026.12.12")

    assert ok is True
    assert any("yt-dlp[default]==2026.12.12" in part for part in calls[2][0])


def test_the_challenge_scripts_are_installed_separately(monkeypatch):
    stub, calls = fake_subprocess([Result(stdout="pip 26.1"), Result(), Result()])
    monkeypatch.setattr(engine_updates, "subprocess", stub)

    assert engine_updates.install("2026.12.12")[0] is True

    ejs = [command for command, _ in calls if any("yt-dlp-ejs" in part for part in command)]
    assert len(ejs) == 1
    assert "--no-deps" in ejs[0]


def test_missing_challenge_scripts_do_not_undo_a_good_update(monkeypatch):
    """The downloader is new and works; the scripts can be fetched at playback."""
    stub, _ = fake_subprocess([
        Result(stdout="pip 26.1"),
        Result(),
        Result(returncode=1, stderr="ERROR: network is unreachable"),
    ])
    monkeypatch.setattr(engine_updates, "subprocess", stub)

    assert engine_updates.install("2026.12.12")[0] is True


# ── the reason ───────────────────────────────────────────────────────────


def test_pip_does_not_inherit_another_programs_pythonpath(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/root/")
    monkeypatch.setenv("PYTHONHOME", "/opt/borrowed")
    env = engine_updates.pip_env()
    assert "PYTHONPATH" not in env and "PYTHONHOME" not in env
    assert env["PYTHONNOUSERSITE"] == "1"


def test_the_reason_is_plain_text_without_colour_codes():
    result = Result(
        returncode=1,
        stderr="\x1b[31mERROR: Could not build wheels for brotli\x1b[0m\nsee above for output",
    )
    reason = engine_updates.describe_failure(["python", "-m", "pip", "install", "x"], result=result)
    assert "ERROR: Could not build wheels for brotli" in reason
    assert "\x1b[" not in reason
    assert "exit code 1" in reason


def test_a_failed_install_keeps_the_reason(monkeypatch, settings):
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.12")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: settings / "backup")
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: "2026.12.6")
    stub, _ = fake_subprocess([
        Result(returncode=1, stderr="ERROR: No matching distribution found for yt-dlp==2026.12.12"),
        Result(returncode=1, stderr="ERROR: No matching distribution found for yt-dlp[default]==2026.12.12"),
    ])
    monkeypatch.setattr(engine_updates, "subprocess", stub)
    engine_updates.write_state({"pending_install": "2026.12.12", "pending_restart": True})

    result = engine_updates.apply_pending_install()

    assert result["status"] == "install_failed"
    assert result["stage"] == "install"
    state = read_state(settings)
    assert "No matching distribution found" in state["last_error"]["message"]
    assert state["last_error"]["stage"] == "install"
    assert state["last_error"]["version"] == "2026.12.12"
    summary = engine_updates.state_summary()
    assert "No matching distribution found" in summary["last_error"]
    assert summary["last_error_stage"] == "install"
    log = (settings / engine_updates.LOG_FILE_NAME).read_text(encoding="utf-8")
    assert "No matching distribution found" in log


def test_a_failed_import_says_what_python_said(monkeypatch):
    stub, _ = fake_subprocess([
        Result(returncode=1, stderr="ModuleNotFoundError: No module named 'yt_dlp'"),
    ])
    monkeypatch.setattr(engine_updates, "subprocess", stub)

    ok, reason = engine_updates.verify("2026.12.12")

    assert ok is False
    assert "No module named 'yt_dlp'" in reason


def test_a_version_that_does_not_match_says_both_versions(monkeypatch):
    stub, _ = fake_subprocess([Result(stdout="2026.10.26\n")])
    monkeypatch.setattr(engine_updates, "subprocess", stub)

    ok, reason = engine_updates.verify("2026.12.12")

    assert ok is False
    assert "2026.10.26" in reason and "2026.12.12" in reason


def test_a_good_update_clears_the_old_reason(monkeypatch, settings):
    settings.mkdir(parents=True, exist_ok=True)
    (settings / engine_updates.STATE_FILE_NAME).write_text(json.dumps({
        "last_result": "rolled_back",
        "last_error": {"at": 1, "stage": "install", "message": "old failure"},
    }), encoding="utf-8")
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.12")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: settings / "backup")
    monkeypatch.setattr(engine_updates, "install", lambda v, **k: (True, ""))
    monkeypatch.setattr(engine_updates, "verify", lambda v, **k: (True, ""))

    assert engine_updates.check_and_update()["status"] == "available"
    assert read_state(settings)["last_error"] is None, "recording a release clears the old failure"

    assert engine_updates.apply_pending_install()["status"] == "updated"
    assert engine_updates.state_summary()["last_error"] is None


def test_ping_carries_the_reason(monkeypatch, settings):
    from fastapi.testclient import TestClient

    import server

    (settings / engine_updates.STATE_FILE_NAME).write_text(json.dumps({
        "last_result": "rolled_back",
        "last_error": {"at": 1, "stage": "verify", "message": "it would not import"},
        "latest": "2026.12.12",
        "current": "2026.12.6",
    }), encoding="utf-8")

    body = TestClient(server.app).get("/ping").json()
    update = body["ytdlp_update"]
    assert update["last_result"] == "rolled_back"
    assert update["last_error"] == "it would not import"
    assert update["last_error_stage"] == "verify"
    assert update["rolled_back_to"] == "2026.12.6"


# ── no failure may reach the panel without words ─────────────────────────
#
# He was shown "still on 2026.12.06 (the log has no reason for it)": the pair
# came back failed with an empty message. These pin every way that happened.

EMPTY_OUTPUTS = [
    Result(returncode=1),
    Result(returncode=1, stdout="", stderr=""),
    Result(returncode=1, stdout="   \n\n", stderr="\r\n"),
    Result(returncode=1, stderr="\x1b[31m\x1b[0m"),
    Result(returncode=2, stdout="x" * 5000),
]


@pytest.mark.parametrize("result", EMPTY_OUTPUTS)
def test_a_failed_pip_always_says_something(monkeypatch, result):
    stub = types.SimpleNamespace(run=lambda *a, **k: result, SubprocessError=Exception)
    monkeypatch.setattr(engine_updates, "subprocess", stub)
    ok, reason = engine_updates.run_pip(["--upgrade", "yt-dlp==1"], 60, "install")
    assert ok is False
    assert reason.strip(), "an empty reason is the bug"
    assert f"exit code {result.returncode}" in reason
    assert "pip" in reason and "yt-dlp==1" in reason


def test_the_reason_names_the_exact_command(monkeypatch):
    stub = types.SimpleNamespace(
        run=lambda *a, **k: Result(returncode=1, stderr="ERROR: nope"), SubprocessError=Exception
    )
    monkeypatch.setattr(engine_updates, "subprocess", stub)
    _, reason = engine_updates.run_pip(["--upgrade", "--no-deps", "yt-dlp==2026.12.12"], 60, "install")
    assert "-m pip install" in reason
    assert "yt-dlp==2026.12.12" in reason
    assert "ERROR: nope" in reason


def test_an_interpreter_that_is_not_there_is_named(monkeypatch):
    monkeypatch.setattr(engine_updates.sys, "executable", "/nowhere/python3")
    ok, reason = engine_updates.install("2026.12.12")
    assert ok is False
    assert "/nowhere/python3" in reason
    assert "not there" in reason


def test_a_python_without_pip_is_named(monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[-1] == "--version":
            return Result(returncode=1, stderr="/usr/bin/python3: No module named pip")
        return Result()

    monkeypatch.setattr(
        engine_updates, "subprocess",
        types.SimpleNamespace(run=run, SubprocessError=Exception),
    )
    ok, reason = engine_updates.install("2026.12.12")
    assert ok is False
    assert "No module named pip" in reason
    assert "pip --version" in reason
    assert len(calls) == 1, "nothing is installed when pip is not there"


def test_a_packaged_build_says_it_cannot_update_itself(monkeypatch):
    monkeypatch.setattr(engine_updates.sys, "frozen", True, raising=False)
    ok, reason = engine_updates.install("2026.12.12")
    assert ok is False
    assert "packaged build" in reason and "next SaveZone build" in reason


def test_a_timeout_is_reported_as_a_timeout(monkeypatch):
    import subprocess as real_subprocess

    def run(command, **kwargs):
        raise real_subprocess.TimeoutExpired(command, kwargs.get("timeout", 600))

    monkeypatch.setattr(
        engine_updates, "subprocess",
        types.SimpleNamespace(run=run, SubprocessError=real_subprocess.SubprocessError,
                              TimeoutExpired=real_subprocess.TimeoutExpired),
    )
    ok, reason = engine_updates.run_pip(["--upgrade", "yt-dlp==1"], 600, "install")
    assert ok is False
    assert "timed out after 600s" in reason


def test_a_check_that_prints_nothing_says_so(monkeypatch):
    stub = types.SimpleNamespace(run=lambda *a, **k: Result(returncode=0), SubprocessError=Exception)
    monkeypatch.setattr(engine_updates, "subprocess", stub)
    ok, reason = engine_updates.verify("2026.12.12")
    assert ok is False
    assert "no version at all" in reason
    assert "no output" in reason


def test_a_rollback_keeps_the_command_when_pip_says_nothing(monkeypatch, settings):
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: "2026.12.12")
    monkeypatch.setattr(engine_updates, "save_backup", lambda v: settings / "backup")
    monkeypatch.setattr(engine_updates, "restore_backup", lambda v=None: "2026.12.6")
    stub = types.SimpleNamespace(
        run=lambda *a, **k: Result(returncode=0, stdout="pip 26.1\n"), SubprocessError=Exception
    )
    monkeypatch.setattr(engine_updates, "subprocess", stub)
    engine_updates.write_state({"pending_install": "2026.12.12", "pending_restart": True})

    result = engine_updates.apply_pending_install()
    assert result["status"] == "install_failed"
    assert result["reason"].strip(), "the panel must never get an empty reason"
    assert engine_updates.state_summary()["last_error"].strip()


def test_a_reasonless_rollback_from_an_older_build_is_explained(settings):
    (settings / engine_updates.STATE_FILE_NAME).write_text(json.dumps({
        "last_result": "rolled_back",
        "latest": "2026.12.12",
        "current": "2026.12.6",
    }), encoding="utf-8")
    summary = engine_updates.state_summary()
    assert summary["last_error"], "an old state file must not leave the panel wordless"
    assert "earlier engine build" in summary["last_error"]


def test_a_failed_update_is_retried_long_before_the_daily_check(monkeypatch, settings):
    (settings / engine_updates.STATE_FILE_NAME).write_text(json.dumps({
        "last_result": "install_failed",
        # Just over an hour: the daily check would still skip this, the retry does not.
        "last_check": __import__("time").time() - 3700,
    }), encoding="utf-8")
    called = []
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda *a, **k: called.append("check") or "2026.12.6")

    result = engine_updates.check_and_update()

    assert called == ["check"], "a failed install is retried within the hour, not tomorrow"
    assert result["status"] == "up-to-date"
