"""Keep the engine's downloader current, and keep the last working copy.

YouTube breaks yt-dlp often, and a pinned downloader fails on whole classes of
videos without saying so. This module checks PyPI, installs a newer release in
the background, verifies that it imports and reports the version it claims, and
rolls back to the copy it saved when it does not.

Nothing here runs on a request path: the check is a daemon thread at startup,
pip runs in a subprocess, and a rollback only swaps files back. Every step is
written to engine_updates.log next to the settings file, and the state file
carries what /ping and the popup report.
"""
from __future__ import annotations

import importlib.util
import json
from contextlib import contextmanager
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from platform_paths import settings_dir

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
# A failed update is retried much sooner than the daily check: he sat on an old
# downloader with a reasonless "rolled_back" until the next day, and the only
# thing that answers "why" is another attempt.
RETRY_AFTER_FAILURE_SECONDS = 60 * 60
ROLLBACK_WINDOW_SECONDS = 7 * 24 * 60 * 60
FIRST_CHECK_DELAY_SECONDS = 15
STATE_FILE_NAME = "engine_updates.json"
LOG_FILE_NAME = "engine_updates.log"

_LOG = logging.getLogger("savezone.updates")
_LOCK = threading.Lock()
_started = threading.Event()


# ── state and log ────────────────────────────────────────────────────────

def state_path() -> Path:
    return settings_dir() / STATE_FILE_NAME


def read_state() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(state: dict) -> None:
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        _LOG.warning("could not write %s", path)


def log_event(kind: str, message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {kind}: {message}"
    _LOG.info(line)
    try:
        path = settings_dir() / LOG_FILE_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


# ── versions ─────────────────────────────────────────────────────────────

def parse_version(raw: str | None) -> tuple:
    """(2026, 12, 6) for "2026.12.6"; () for anything that is not dated."""
    match = re.match(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})(?:\.(\d+))?", str(raw or ""))
    if not match:
        return ()
    return tuple(int(part) for part in match.groups() if part is not None)


def is_newer(candidate: str | None, current: str | None) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return bool(new) and bool(old) and new > old


def installed_version() -> str | None:
    try:
        from importlib.metadata import version

        return version("yt-dlp")
    except Exception:  # noqa: BLE001 - metadata can be missing in a broken install
        return None


def requires_python_ok(requires_python: str | None, python_version: tuple | None = None) -> bool:
    """Can this interpreter install a release with that Requires-Python?

    Only the common lower-bound form (">=3.11") is understood; anything else
    is treated as compatible rather than blocking an update.
    """
    if not requires_python:
        return True
    match = re.match(r">=\s*(\d+)\.(\d+)", str(requires_python))
    if not match:
        return True
    have = python_version or sys.version_info[:2]
    return tuple(have) >= (int(match.group(1)), int(match.group(2)))


def newest_compatible(payload: dict, python_version: tuple | None = None) -> str | None:
    """The newest release this Python can actually install.

    PyPI's info.version is the newest release overall, which on an older
    interpreter is exactly the version pip then refuses with
    "requires a different python version". That used to fail every day.
    """
    info = payload.get("info") or {}
    latest = str(info.get("version") or "")
    if latest and requires_python_ok(info.get("requires_python"), python_version):
        return latest
    candidates = []
    for version, files in (payload.get("releases") or {}).items():
        if not files:
            continue
        parsed = parse_version(version)
        if len(parsed) != 3:
            continue  # dev builds carry a fourth part
        if not requires_python_ok((files[0] or {}).get("requires_python"), python_version):
            continue
        candidates.append((parsed, version))
    if not candidates:
        return latest or None
    return max(candidates)[1]


def latest_version(timeout: float = 10.0) -> str | None:
    try:
        with urllib.request.urlopen(PYPI_URL, timeout=timeout) as response:  # noqa: S310
            data = json.loads(response.read().decode("utf-8"))
        return newest_compatible(data)
    except Exception as exc:  # noqa: BLE001 - offline is normal, not fatal
        log_event("check", f"could not reach PyPI: {exc}")
        return None


# ── the working copy ─────────────────────────────────────────────────────

def package_dir() -> Path | None:
    try:
        spec = importlib.util.find_spec("yt_dlp")
    except (ImportError, ValueError):
        return None
    if not spec or not spec.submodule_search_locations:
        return None
    return Path(list(spec.submodule_search_locations)[0])


def backup_path(version: str | None) -> Path:
    return settings_dir() / "ytdlp_backup" / (version or "unknown")


def dist_info_backup_path(version: str | None) -> Path:
    return settings_dir() / "ytdlp_backup" / f"{version or 'unknown'}-dist-info"


def dist_info_dirs() -> list[Path]:
    """The yt_dlp-*.dist-info folders pip wrote next to the package.

    Restoring the package without these leaves the metadata reporting the
    version that was just rolled back: /ping then lies and the next check
    decides it is up to date and never tries again.
    """
    source = package_dir()
    if not source:
        return []
    try:
        return sorted(p for p in source.parent.glob("yt_dlp-*.dist-info") if p.is_dir())
    except OSError:
        return []


def save_backup(version: str | None) -> Path | None:
    """Copy the installed package aside so a bad release can be undone offline."""
    source = package_dir()
    if not source or not version:
        return None
    target = backup_path(version)
    try:
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)
        log_event("backup", f"saved yt-dlp {version} to {target}")
    except OSError as exc:
        log_event("backup", f"could not save a copy of yt-dlp {version}: {exc}")
        return None

    infos = dist_info_dirs()
    info_target = dist_info_backup_path(version)
    try:
        if info_target.exists():
            shutil.rmtree(info_target)
        info_target.mkdir(parents=True, exist_ok=True)
        for info in infos:
            shutil.copytree(info, info_target / info.name, dirs_exist_ok=True)
        if infos:
            log_event("backup", f"saved {len(infos)} metadata folder(s) for yt-dlp {version}")
        return target
    except OSError as exc:
        log_event("backup", f"could not save a copy of yt-dlp {version}: {exc}")
        return None


def restore_dist_info(version: str) -> bool:
    """Put the matching yt_dlp-*.dist-info back where pip looks for it."""
    saved = dist_info_backup_path(version)
    parent = (package_dir() or Path("/nonexistent")).parent
    if not saved.is_dir() or not parent.is_dir():
        return False
    try:
        for existing in parent.glob("yt_dlp-*.dist-info"):
            shutil.rmtree(existing, ignore_errors=True)
        restored = 0
        for info in saved.iterdir():
            if info.is_dir():
                shutil.copytree(info, parent / info.name, dirs_exist_ok=True)
                restored += 1
        if restored:
            log_event("rollback", f"restored {restored} metadata folder(s) for yt-dlp {version}")
            return True
        return False
    except OSError as exc:
        log_event("rollback", f"could not restore yt-dlp {version} metadata: {exc}")
        return False


def reinstall_metadata(version: str, timeout: float = 600.0) -> bool:
    """Last resort: pip rewrites both the files and the metadata record."""
    ok, reason = run_pip(
        ["--force-reinstall", "--no-deps", f"yt-dlp=={version}"], timeout, "rollback"
    )
    if not ok:
        log_event("rollback", f"pip could not rewrite yt-dlp {version}: {reason}")
    return ok


def restore_backup(version: str | None = None) -> str | None:
    """Put the saved copy back over the installed package. No network needed."""
    state = read_state()
    version = version or state.get("previous") or state.get("current")
    target = package_dir()
    source = backup_path(version)
    if not version or not target or not source.is_dir():
        return None
    try:
        # Overwrite in place: a site-packages the user cannot delete from (a
        # system Python) must still be restorable, and a failed rmtree used to
        # leave copytree failing with "File exists".
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(source, target, dirs_exist_ok=True)
        importlib.invalidate_caches()
        log_event("rollback", f"restored yt-dlp {version} from {source}")
        if not restore_dist_info(version):
            # No saved metadata to put back: let pip rewrite the record so the
            # version it reports matches the files that are actually there.
            log_event("rollback", f"no saved metadata for yt-dlp {version}; asking pip to rewrite it")
            threading.Thread(target=reinstall_metadata, args=(version,), daemon=True).start()
        return version
    except OSError as exc:
        log_event("rollback", f"could not restore yt-dlp {version}: {exc}")
        return None


# ── install and verify ───────────────────────────────────────────────────

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_BORROWED_PYTHON_ENV = (
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "PYTHONEXECUTABLE",
    "PIP_REQUIRE_VIRTUALENV",
)


def pip_env() -> dict:
    """A clean environment for pip.

    A PYTHONPATH left over from another program (or a profile folder this user
    cannot read) makes pip walk into it and die with a permission error before
    it installs anything. The user's own variables are not pip's business, so
    they are dropped for the subprocess only.
    """
    env = dict(os.environ)
    for name in _BORROWED_PYTHON_ENV:
        env.pop(name, None)
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_NO_INPUT"] = "1"
    return env


def plain_text(text: str) -> str:
    """pip's output without colour codes or carriage returns."""
    return _ANSI.sub("", text or "").replace("\r", "")


def output_tail(result, lines: int = 2, width: int = 200) -> str:
    """What the command complained about, short enough for the panel.

    pip can print a screenful (every version it knows, for a missing one), so
    the error line wins and the rest is left to engine_updates.log.
    """
    text = plain_text(
        (getattr(result, "stdout", "") or "") + "\n" + (getattr(result, "stderr", "") or "")
    )
    kept = [line.strip() for line in text.splitlines() if line.strip()]
    errors = [line for line in kept if "error:" in line.lower()]
    chosen = errors[-1:] if errors else kept[-lines:]
    return " / ".join(line[:width] for line in chosen)


def describe_failure(command, *, result=None, exc=None, timeout=None) -> str:
    """What ran, how it ended, and what it said. Never empty.

    The popup once had a rollback with no reason at all, which left the person
    reading the panel with a code and nothing to do about it. Every failure now
    carries the command, the exit code (or the exception, or the timeout) and
    the last lines of output, so there is always something to act on.
    """
    if timeout:
        how = f"timed out after {timeout:.0f}s"
    elif exc is not None:
        how = f"{exc.__class__.__name__}: {exc!r}"
    else:
        how = f"exit code {getattr(result, 'returncode', 'unknown')}"
    said = output_tail(result) if result is not None else ""
    return f"{' '.join(str(part) for part in command)} -> {how}" + (
        f" -> {said}" if said else " -> no output"
    )


def preflight_pip(timeout: float = 60.0) -> tuple[bool, str]:
    """Can this engine update itself at all? Returns (yes, why not).

    A packaged build, a missing interpreter and a Python without pip all fail
    the same way from the inside: pip never starts. Asking first turns that
    into a sentence the panel can print.
    """
    if getattr(sys, "frozen", False):
        return False, (
            "this engine is a packaged build with no Python package manager, so it cannot "
            "update the downloader itself; install the next SaveZone build instead"
        )
    exe = sys.executable or ""
    if not exe or not os.path.exists(exe):
        return False, f"the Python this engine runs on is not there ({exe or 'no path'})"
    command = [exe, "-m", "pip", "--version"]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, env=pip_env(),
        )
    except subprocess.TimeoutExpired as exc:
        return False, describe_failure(command, result=exc, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, describe_failure(command, exc=exc)
    if getattr(result, "returncode", 1) != 0:
        return False, describe_failure(command, result=result)
    return True, ""


def run_pip(args: list, timeout: float, stage: str) -> tuple[bool, str]:
    """Run one pip install and return (worked, why not)."""
    command = [
        sys.executable, "-m", "pip", "install", "--no-input",
        "--disable-pip-version-check", *args,
    ]
    log_event(stage, " ".join(command))
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, env=pip_env(),
        )
    except subprocess.TimeoutExpired as exc:
        reason = describe_failure(command, result=exc, timeout=timeout)
        log_event(stage, reason)
        return False, reason
    except (OSError, subprocess.SubprocessError) as exc:
        reason = describe_failure(command, exc=exc)
        log_event(stage, reason)
        return False, reason
    if getattr(result, "returncode", 0) != 0:
        reason = describe_failure(command, result=result)
        log_event(stage, reason)
        detail = output_tail(result, lines=6, width=400)
        if detail and detail not in reason:
            # The panel gets one line; the log keeps the rest of what it said.
            log_event(stage, f"output: {detail}")
        return False, reason
    return True, ""


def challenge_scripts_enabled() -> bool:
    """Is the engine allowed to fetch yt-dlp-ejs, YouTube's challenge scripts?

    Refusing is documented and real: SAVEZONE_NO_CHALLENGE_SCRIPTS=1 in the
    environment, or "challenge_scripts_download": false in settings.json.
    Without them YouTube's signed stream URLs cannot be produced, so the panel
    says plainly what will fail.
    """
    if os.environ.get("SAVEZONE_NO_CHALLENGE_SCRIPTS", "").strip() not in ("", "0", "false", "False"):
        return False
    try:
        data = json.loads((settings_dir() / "settings.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - no settings file means the default
        return True
    return bool(data.get("challenge_scripts_download", True))


# A second installer waits for a live one. The pre-flight can run for minutes on
# a slow network, and starting the engine halfway through file swaps is worse
# than waiting. A lock older than this, or one whose process is gone, is from a
# run that died and is removed instead of waited on: that is the only bound.
INSTALL_LOCK_STALE_SECONDS = 1800.0
# A release that failed its install is not retried on every single launch.
INSTALL_RETRY_DELAY_SECONDS = 6 * 3600.0

# Depth is per thread, not per process: two threads installing at once must
# still take the file lock, and a thread that never released must not make the
# next thread skip it.
_local = threading.local()


def _depth() -> int:
    return getattr(_local, "depth", 0)


def _set_depth(value: int) -> None:
    _local.depth = value


def install_lock_path():
    return settings_dir() / "install.lock"


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) is not a probe on Windows; ask the kernel instead.
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def lock_is_stale(path) -> bool:
    """Is this lock file from a run that is gone?

    The file carries the pid and the time it was taken. A dead pid, an
    unreadable body, or a lock older than INSTALL_LOCK_STALE_SECONDS means the
    run that held it is not coming back.
    """
    try:
        body = path.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    pid_text, _, stamp_text = body.partition("\n")
    try:
        pid = int(pid_text.strip() or 0)
        taken_at = float(stamp_text.strip() or 0)
    except ValueError:
        return True
    if not taken_at or (time.time() - taken_at) > INSTALL_LOCK_STALE_SECONDS:
        return True
    if pid and pid != os.getpid() and not _process_alive(pid):
        return True
    return False


@contextmanager
def install_lock():
    """One installer at a time, across processes and across threads.

    The pre-flight runs from the launcher while an engine may still be up from
    an older start, and the challenge scripts can be installed at the same
    time. Two pip runs into the same venv is how a half-written package
    happens, so whoever gets the lock installs and the other one waits. The
    wait lasts as long as the holder lives; a lock left by a killed run is
    removed by the stale rule instead of waited on.
    """
    if _depth():
        # Same thread, already holding it: install() asks for the challenge
        # scripts, which installs through pip as well.
        _set_depth(_depth() + 1)
        try:
            yield True
        finally:
            _set_depth(_depth() - 1)
        return

    path = install_lock_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log_event("install", f"cannot use the install folder ({exc}); installing without a lock")
        _set_depth(1)
        try:
            yield True
        finally:
            _set_depth(0)
        return

    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if lock_is_stale(path):
                log_event("install", "removed an install lock left behind by a run that is gone")
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
            # A live installer is swapping files right now. Waiting is the
            # point: an engine started mid-swap would import a half-written
            # package. The stale rule above is the only bound.
            time.sleep(0.5)
            continue
        try:
            os.write(fd, f"{os.getpid()}\n{time.time()}".encode())
        finally:
            os.close(fd)
        break

    _set_depth(1)
    try:
        yield True
    finally:
        _set_depth(0)
        # Only the owner removes the lock. Another process may have taken it
        # over after a stale removal, and deleting its lock would let a third
        # installer in mid-swap.
        try:
            owner = int(path.read_text(encoding="utf-8").partition("\n")[0].strip() or 0)
        except (OSError, ValueError):
            owner = 0
        if owner == os.getpid():
            try:
                path.unlink()
            except OSError:
                pass


def install_retry_ready() -> tuple[bool, float]:
    """May a failed release be tried again, and if not, how long is left?

    A release that fails its install stays pending, but a launch that keeps
    retrying it every time is a machine that never gets a working engine. The
    wait is INSTALL_RETRY_DELAY_SECONDS from the last attempt.
    """
    with _LOCK:
        state = read_state()
    if state.get("last_result") != "install_failed":
        return True, 0.0
    last = float(state.get("last_install_attempt") or 0)
    left = INSTALL_RETRY_DELAY_SECONDS - (time.time() - last)
    return (left <= 0), max(0.0, left)


def ensure_challenge_scripts(timeout: float = 600.0) -> bool:
    """Add yt-dlp-ejs, the challenge scripts YouTube's signed URLs need.

    A ``pip install yt-dlp==X`` has no challenge scripts, so the engine asks
    for them once at startup instead of waiting for the next release. They are
    a small pure-Python package with no dependencies, installed on their own:
    the ``[default]`` extra would drag in brotli, requests, pycryptodomex and
    websockets as well, and a wheel that does not match the user's Python turns
    a working install into a failed one.
    """
    if not challenge_scripts_enabled():
        log_event(
            "install",
            "challenge scripts (yt-dlp-ejs) were not downloaded, because that is turned off; "
            "YouTube playback may fail without them",
        )
        return False
    with install_lock() as mine:
        if not mine:
            return False
        ok, reason = run_pip(["--upgrade", "--no-deps", "yt-dlp-ejs"], timeout, "install")
    if ok:
        log_event("install", "challenge scripts (yt-dlp-ejs) are installed")
        return True
    log_event("install", f"could not add the challenge scripts: {reason}")
    return False


def install(version: str, timeout: float = 600.0) -> tuple[bool, str]:
    """Install one release. Returns (worked, why not).

    ``--no-deps`` first: yt-dlp itself is a single pure-Python wheel with no
    required dependencies, so the common case installs without a resolver and
    without a C build. The ``[default]`` extra is the fallback for a machine
    that wants the rest of it, and the challenge scripts are installed
    separately either way, because they are what YouTube playback needs.
    """
    ready, why = preflight_pip()
    if not ready:
        log_event("install", f"cannot update the downloader: {why}")
        return False, f"cannot update the downloader: {why}"
    ok, reason = run_pip(["--upgrade", "--no-deps", f"yt-dlp=={version}"], timeout, "install")
    if not ok:
        log_event("install", "retrying with the full set of extras")
        full_ok, full_reason = run_pip(
            ["--upgrade", f"yt-dlp[default]=={version}"], timeout, "install"
        )
        if not full_ok:
            return False, f"plain install: {reason} | full install: {full_reason}"
    if not ensure_challenge_scripts(timeout=timeout):
        # The downloader is new and works; the scripts can still be fetched from
        # GitHub at playback time, so this is a note, not a rollback.
        log_event("install", f"yt-dlp {version} installed without the challenge scripts")
    return True, ""


def verify(version: str, timeout: float = 120.0) -> tuple[bool, str]:
    """A new release has to import and report the version it was installed as."""
    command = [sys.executable, "-c", "import yt_dlp; print(yt_dlp.version.__version__)"]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, env=pip_env(),
        )
    except subprocess.TimeoutExpired as exc:
        reason = describe_failure(command, result=exc, timeout=timeout)
        log_event("verify", reason)
        return False, reason
    except (OSError, subprocess.SubprocessError) as exc:
        reason = describe_failure(command, exc=exc)
        log_event("verify", reason)
        return False, reason
    reported = plain_text(result.stdout or "").strip()
    # PyPI calls a release "2026.12.6" and the module can report "2026.12.06".
    # Comparing the strings made a good install look broken, so every release
    # with a single-digit month or day was installed and rolled straight back.
    same_release = bool(parse_version(reported)) and (
        parse_version(reported) == parse_version(version)
    )
    if result.returncode != 0 or not same_release:
        if result.returncode != 0:
            reason = f"it would not import: {describe_failure(command, result=result)}"
        elif reported:
            reason = f"it reports {reported} instead of {version}"
        else:
            reason = (
                "it printed no version at all: "
                + describe_failure(command, result=result)
            )
        log_event(
            "verify",
            f"yt-dlp {version} did not pass its check (exit {result.returncode}, said {reported or 'nothing'})",
        )
        return False, reason
    return True, ""


# ── the update itself ────────────────────────────────────────────────────

def check_and_update(force: bool = False) -> dict:
    """Look for a newer release and record it. Install nothing.

    Installing a release into the venv a running engine is using is the defect
    the review found: yt-dlp lazy-loads its extractors, so the process keeps the
    old core in memory while the files on disk are new. The release is only
    recorded here; the launcher's pre-flight (preflight_install.py) installs it
    before it starts a process that imports yt-dlp, so no running engine ever
    swaps the files underneath itself.
    """
    with _LOCK:
        state = read_state()
        now = time.time()
        since = now - float(state.get("last_check") or 0)
        wait = (
            RETRY_AFTER_FAILURE_SECONDS
            if state.get("last_result") in ("install_failed", "no-backup")
            else CHECK_INTERVAL_SECONDS
        )
        if not force and since < wait:
            return {"status": "skipped", "reason": "checked recently"}

        current = installed_version()
        latest = latest_version()
        state["last_check"] = now
        state["latest"] = latest

        if not latest or not is_newer(latest, current):
            state["last_result"] = "up-to-date"
            write_state(state)
            return {"status": "up-to-date", "current": current, "latest": latest}

        # A release that already failed its install is recorded again, but it
        # does not ask for another restart by itself: an engine that restarts
        # itself every hour to retry a bad release would keep cutting playback
        # for nothing. The button stays, so the retry is the user's call.
        # Its failure state stays too: the hourly check must not reset it to
        # "available", or install_retry_ready() would forget the six-hour wait
        # and the popup would lose the reason.
        error = state.get("last_error")
        failed_version = (
            (error.get("version") if isinstance(error, dict) else None)
            or state.get("pending_install")
        )
        same_failed = (state.get("last_result") == "install_failed"
                       and (failed_version is None or failed_version == latest))
        if same_failed:
            # Keep the failure and its reason, but keep the button too: the
            # user may retry, and the six-hour gate decides when that runs.
            state["pending_install"] = latest
            write_state(state)
            return {
                "status": "available", "current": current, "to": latest,
                "ask_restart": False,
            }
        state.update({
            "pending_install": latest,
            "pending_restart": True,
            "last_result": "available",
            "last_error": None,
        })
        write_state(state)
        log_event("update", f"yt-dlp {latest} is available; it installs when the engine restarts")
        return {
            "status": "available", "current": current, "to": latest,
            "ask_restart": not same_failed,
        }


def pending_install_version() -> str | None:
    """The release the next start has to install, if there is one."""
    with _LOCK:
        state = read_state()
    target = state.get("pending_install")
    return str(target) if target else None


def apply_pending_install() -> dict:
    """Install the recorded release. Only the pre-flight calls this.

    Called by preflight_install.py, from a process that has not imported yt_dlp,
    before the launcher starts the engine: save the working copy, install,
    verify. A release that fails its check is rolled back and the engine still
    starts, on the old version, with last_result "install_failed" so the popup
    can say what happened. The next launch retries it only after
    INSTALL_RETRY_DELAY_SECONDS.
    """
    with install_lock() as mine:
        if not mine:
            return {"status": "busy", "current": installed_version()}
        return _apply_pending_install_locked()


def _apply_pending_install_locked() -> dict:
    with _LOCK:
        state = read_state()
        target = state.get("pending_install")
        current = installed_version()
        if not target:
            return {"status": "nothing", "current": current}
        now = time.time()
        state["last_install_attempt"] = now
        write_state(state)

        if not save_backup(current):
            state.update({
                "last_result": "install_failed",
                "pending_install": None,
                "pending_restart": True,
                "last_error": {
                    "at": now, "stage": "backup", "version": target,
                    "message": "a copy of the working downloader could not be saved, so nothing was installed",
                },
            })
            write_state(state)
            log_event("update", f"kept yt-dlp {current}: no copy of it could be saved first")
            return {"status": "install_failed", "reason": "could not save the working copy"}

        ok, reason = install(target)
        stage = "install"
        if ok:
            ok, reason = verify(target)
            stage = "verify"

        if ok:
            state.update({
                "current": target,
                "previous": current,
                "updated_at": now,
                "pending_install": None,
                "pending_restart": True,
                "last_result": "updated",
                "last_error": None,
            })
            write_state(state)
            log_event("update", f"yt-dlp {current} -> {target}; the restart finishes it")
            return {"status": "updated", "from": current, "to": target}

        restored = restore_backup(current)
        state.update({
            # The release stays pending: the restart that just failed is over,
            # and the button is how the user asks for another try.
            "pending_restart": True,
            "last_result": "install_failed",
            "last_error": {"at": now, "stage": stage, "version": target, "message": reason},
        })
        if restored:
            state["current"] = restored
        write_state(state)
        log_event("update", f"yt-dlp {target} did not pass its check; kept {restored or current} ({stage}: {reason})")
        return {
            "status": "install_failed", "from": current, "to": target,
            "restored": restored or current, "reason": reason, "stage": stage,
        }


def note_extraction_failure(video_id: str = "") -> str | None:
    """Undo a recent auto-update that stopped extraction working.

    Only fires inside the rollback window and only once per update: a video
    that is genuinely gone must not roll the engine back and forth.
    """
    state = read_state()
    previous = state.get("previous")
    updated_at = float(state.get("updated_at") or 0)
    if not previous or not updated_at:
        return None
    if time.time() - updated_at > ROLLBACK_WINDOW_SECONDS:
        return None
    if state.get("last_result") == "rolled_back":
        return None

    restored = restore_backup(previous)
    now = time.time()
    state.update({
        "current": previous,
        "previous": None,
        "updated_at": now,
        # Nothing is left to finish: the update never took effect in this
        # process, and the files are back to the version it is running. A
        # True here made the popup say "restart to finish the update" about
        # an update that was undone, until the next engine start cleared it.
        "pending_restart": False,
        "last_result": "rolled_back",
        "last_error": {
            "at": now,
            "stage": "playback",
            "version": state.get("latest"),
            "message": (
                "video "
                + (video_id or "playback")
                + " stopped working after the update, so the previous downloader was put back"
            ),
        },
    })
    history = list(state.get("history") or [])
    history.append({"at": now, "from": state.get("latest"), "to": previous,
                    "result": "rolled_back", "video": video_id})
    state["history"] = history[-20:]
    write_state(state)
    log_event("rollback", f"extraction failed for {video_id or 'a video'}; back to yt-dlp {previous}")

    # Make the environment agree with the files again; the copy already works
    # offline, so a failure here changes nothing the user can see.
    threading.Thread(target=lambda: install(previous), daemon=True).start()
    return restored or previous


def clear_pending_restart_on_start() -> bool:
    """After a restart on the new version there is nothing left to finish.

    Without this the popup says "restart to finish the update" forever: the
    flag was only ever cleared by a rollback.
    """
    with _LOCK:
        state = read_state()
        if not state.get("pending_restart"):
            return False
        if state.get("last_result") != "updated":
            # The restart happened, but not to install a new downloader: an
            # install that failed also restarts, and it must not be reported as
            # a finished update.
            return False
        running = installed_version()
        wanted = state.get("current")
        if not parse_version(running) or parse_version(running) != parse_version(wanted):
            return False
        state["pending_restart"] = False
        state["restarted_at"] = time.time()
        write_state(state)
        log_event("restart", f"yt-dlp {running} is running; the update is finished")
        return True


def state_summary() -> dict:
    state = read_state()
    error = state.get("last_error") or {}
    rolled_back = state.get("last_result") == "rolled_back"
    message = str(error.get("message") or "").strip()
    failed = state.get("last_result") in ("rolled_back", "failed", "install_failed")
    if failed and not message:
        # A state file written by an engine that only kept the code. Saying so
        # is honest, and the retry below replaces it with the real reason.
        message = (
            "that attempt was recorded by an earlier engine build, which did not keep the "
            "reason; the engine retries it and will record what happens"
        )
    return {
        "installed": installed_version(),
        "latest": state.get("latest"),
        "pending_restart": bool(state.get("pending_restart")),
        "pending_install": state.get("pending_install"),
        "last_result": state.get("last_result"),
        "rolled_back_to": (state.get("current") or installed_version()) if rolled_back else None,
        # Why the last attempt did not stick, so the popup can print the reason
        # instead of a bare "rolled_back".
        "last_error": (message or None) if failed else None,
        "last_error_stage": (error.get("stage") or None) if failed else None,
        "last_error_version": (error.get("version") or None) if failed else None,
        "checked_at": state.get("last_check"),
    }


def _ignore_release(result: dict) -> None:
    return None


# Nothing is told here any more. The check only records a release: the footer
# button is the only thing that restarts the engine mid-session, and a pending
# install is applied at the next start, before any work is served. _ignore_release
# stays as the default for a bare updater that is run on its own.
on_release_available = _ignore_release


def start_background_updater() -> None:
    """One check at startup, then daily. Never blocks a request."""
    if _started.is_set():
        return
    _started.set()
    if os.environ.get("SAVEZONE_NO_UPDATE_CHECK"):
        log_event("check", "disabled by SAVEZONE_NO_UPDATE_CHECK")
        return
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        # A test run must never reach PyPI or touch the installed downloader.
        log_event("check", "disabled under pytest")
        return

    def loop() -> None:
        # Let the engine answer its first requests before pip starts working.
        time.sleep(FIRST_CHECK_DELAY_SECONDS)
        while True:
            try:
                result = check_and_update()
                # A release is only recorded. Nothing asks for a restart: the
                # next engine start installs it before serving any work, and
                # the footer button is there for someone who does not want to
                # wait for that.
                delay = CHECK_INTERVAL_SECONDS
                if isinstance(result, dict) and result.get("status") in ("install_failed", "failed"):
                    delay = RETRY_AFTER_FAILURE_SECONDS
            except Exception as exc:  # noqa: BLE001 - the updater must never kill the engine
                log_event("check", f"update check failed: {exc!r}")
                # A check that dies without writing state leaves the panel
                # showing an old result and no way to tell what happened.
                try:
                    failed = read_state()
                    failed.update({
                        "last_result": "failed",
                        "last_error": {
                            "at": time.time(),
                            "stage": "crash",
                            "version": failed.get("latest"),
                            "message": (
                                "the update check itself failed: "
                                f"{exc.__class__.__name__}: {exc!r}"
                            ),
                        },
                    })
                    write_state(failed)
                except Exception:  # noqa: BLE001 - reporting must not raise either
                    pass
                delay = RETRY_AFTER_FAILURE_SECONDS
            time.sleep(delay)

    threading.Thread(target=loop, name="ytdlp-updater", daemon=True).start()
