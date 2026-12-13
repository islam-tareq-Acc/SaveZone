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
    command = [
        sys.executable, "-m", "pip", "install", "--force-reinstall", "--no-input",
        "--disable-pip-version-check", f"yt-dlp=={version}",
    ]
    log_event("rollback", " ".join(command))
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        log_event("rollback", f"pip could not run: {exc}")
        return False
    if result.returncode != 0:
        tail = [line[:200] for line in (result.stderr or result.stdout or "").strip().splitlines()[-3:]]
        log_event("rollback", f"pip failed ({result.returncode}): {' / '.join(tail)}")
        return False
    return True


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

def install(version: str, timeout: float = 600.0) -> bool:
    command = [
        sys.executable, "-m", "pip", "install", "--upgrade", "--no-input",
        "--disable-pip-version-check", f"yt-dlp=={version}",
    ]
    log_event("install", " ".join(command))
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        log_event("install", f"pip could not run: {exc}")
        return False
    if result.returncode != 0:
        tail = [line[:200] for line in (result.stderr or result.stdout or "").strip().splitlines()[-3:]]
        log_event("install", f"pip failed ({result.returncode}): {' / '.join(tail)}")
        return False
    return True


def verify(version: str, timeout: float = 120.0) -> bool:
    """A new release has to import and report the version it was installed as."""
    command = [sys.executable, "-c", "import yt_dlp; print(yt_dlp.version.__version__)"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        log_event("verify", f"could not run the check: {exc}")
        return False
    reported = (result.stdout or "").strip()
    # PyPI calls a release "2026.12.6" and the module can report "2026.12.06".
    # Comparing the strings made a good install look broken, so every release
    # with a single-digit month or day was installed and rolled straight back.
    same_release = bool(parse_version(reported)) and (
        parse_version(reported) == parse_version(version)
    )
    if result.returncode != 0 or not same_release:
        log_event(
            "verify",
            f"yt-dlp {version} did not pass its check (exit {result.returncode}, said {reported or 'nothing'})",
        )
        return False
    return True


# ── the update itself ────────────────────────────────────────────────────

def check_and_update(force: bool = False) -> dict:
    """Look for a newer release, install it, verify it, undo it if it is bad."""
    with _LOCK:
        state = read_state()
        now = time.time()
        if not force and now - float(state.get("last_check") or 0) < CHECK_INTERVAL_SECONDS:
            return {"status": "skipped", "reason": "checked recently"}

        current = installed_version()
        latest = latest_version()
        state["last_check"] = now
        state["latest"] = latest

        if not latest or not is_newer(latest, current):
            state["last_result"] = "up-to-date"
            write_state(state)
            return {"status": "up-to-date", "current": current, "latest": latest}

        if not save_backup(current):
            state["last_result"] = "no-backup"
            write_state(state)
            log_event("update", f"kept yt-dlp {current}: no copy of it could be saved first")
            return {"status": "failed", "reason": "could not save the working copy", "current": current}

        if not install(latest) or not verify(latest):
            restored = restore_backup(current)
            state.update({"previous": None, "pending_restart": False, "last_result": "rolled_back"})
            write_state(state)
            log_event("rollback", f"yt-dlp {latest} did not pass its check; kept {restored or current}")
            return {"status": "rolled_back", "from": current, "to": latest, "restored": restored or current}

        state.update({
            "current": latest,
            "previous": current,
            "updated_at": now,
            "pending_restart": True,
            "last_result": "updated",
        })
        history = list(state.get("history") or [])
        history.append({"at": now, "from": current, "to": latest, "result": "updated"})
        state["history"] = history[-20:]
        write_state(state)
        log_event("update", f"yt-dlp {current} -> {latest}; the next engine start uses it")
        return {"status": "updated", "from": current, "to": latest}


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
    return {
        "installed": installed_version(),
        "latest": state.get("latest"),
        "pending_restart": bool(state.get("pending_restart")),
        "last_result": state.get("last_result"),
        "rolled_back_to": state.get("current") if state.get("last_result") == "rolled_back" else None,
        "checked_at": state.get("last_check"),
    }


def _ignore_update(result: dict) -> None:
    return None


# Who to tell when a new downloader was installed. The engine swaps this for
# its own restart request; the default does nothing (a bare updater is still
# usable on its own).
on_updated = _ignore_update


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
                if isinstance(result, dict) and result.get("status") == "updated":
                    # The new downloader only exists for a process that starts
                    # after this one. Nobody should have to open a CMD window
                    # for that: the engine asks its launcher to restart it as
                    # soon as the download queue is empty.
                    on_updated(result)
            except Exception as exc:  # noqa: BLE001 - the updater must never kill the engine
                log_event("check", f"update check failed: {exc}")
            time.sleep(CHECK_INTERVAL_SECONDS)

    threading.Thread(target=loop, name="ytdlp-updater", daemon=True).start()
