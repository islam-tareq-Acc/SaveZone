"""A JavaScript runtime for yt-dlp: found if it is there, fetched once if not.

yt-dlp solves YouTube's JavaScript challenges in an external runtime since
2025.11; its own built-in interpreter is no longer enough. The challenges are
what produce the signed stream URLs, so without a runtime the YouTube clients
that hand over audio-only formats answer with an empty or SABR-only list and
playback ends as "no playable audio" with nothing pointing at the cause.
See https://github.com/yt-dlp/yt-dlp/wiki/ejs

Order of preference:

1. a runtime that sits next to the engine (``deno.exe`` beside it),
2. ``deno``, ``node`` or ``quickjs`` already on PATH,
3. one download of Deno into the machine-local state folder, in the
   background, so a normal Windows install needs nothing from the user.

Everything here is best effort. A failure returns ``None`` and the engine
keeps working exactly as it did before, just without the extra clients.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

# yt-dlp's keys for the runtimes it supports, in the order we prefer them.
# Deno first: it is yt-dlp's recommended runtime, and the only one it can use
# to fetch the challenge scripts from npm if the local package is missing.
RUNTIME_ORDER = ("deno", "node", "quickjs")

# Minimum versions yt-dlp accepts (2026.06 raised them). A runtime older than
# these is reported but not offered, because yt-dlp would refuse it anyway.
MIN_VERSIONS = {"deno": (2, 3, 0), "node": (22, 0, 0), "quickjs": (0, 0, 0)}

DENO_ASSETS = {
    ("Windows", "AMD64"): "deno-x86_64-pc-windows-msvc.zip",
    ("Windows", "x86"): "deno-x86_64-pc-windows-msvc.zip",
    ("Linux", "x86_64"): "deno-x86_64-unknown-linux-gnu.zip",
    ("Linux", "aarch64"): "deno-aarch64-unknown-linux-gnu.zip",
    ("Darwin", "x86_64"): "deno-x86_64-apple-darwin.zip",
    ("Darwin", "arm64"): "deno-aarch64-apple-darwin.zip",
}
# Pinned on purpose. The engine fetches one known Deno build, not whatever
# "latest" happens to be, and refuses an archive whose checksum does not match
# the one published for that release. A moving target in the middle of a
# download path is how a compromised or half-published asset gets in.
DENO_VERSION = "2.9.9"
DENO_SHA256 = {
    "deno-x86_64-pc-windows-msvc.zip":
        "efdeb5d780faba02b4af2dddaaae6b360c188f97f0e43774df56e0240b7aeade",
    "deno-x86_64-unknown-linux-gnu.zip":
        "96d071a7efe3104f3aab665ea4cfd7be8268a9b0e1ecdb4648b0108da91dd909",
    "deno-aarch64-unknown-linux-gnu.zip":
        "038787cef2029b4c8260abfea17bbfd7b7af2d62e023d4d629d0006848c36df1",
    "deno-x86_64-apple-darwin.zip":
        "a9b39ef1fb1839eb3a5c37573f3967ce43be4ea0cc0592cacec7a924b2f9e6cb",
    "deno-aarch64-apple-darwin.zip":
        "09a92f9c78ae8f6215631156dd5585f038aa81f9e20d185d6f8a7dcfe925e17f",
}
DENO_SIZE_MB = {
    "deno-x86_64-pc-windows-msvc.zip": 45,
    "deno-x86_64-unknown-linux-gnu.zip": 43,
    "deno-aarch64-unknown-linux-gnu.zip": 44,
    "deno-x86_64-apple-darwin.zip": 44,
    "deno-aarch64-apple-darwin.zip": 40,
}
DENO_DOWNLOAD_URL = "https://github.com/denoland/deno/releases/download/v{version}/{asset}"

DOWNLOAD_TIMEOUT_S = 180
PROBE_TIMEOUT_S = 15

_lock = threading.Lock()
_found: dict | None = None
_found_checked = False
_download_state: dict = {"state": "idle", "detail": None, "at": None}


def _exe(name: str) -> str:
    return f"{name}.exe" if os.name == "nt" else name


def _state_dir() -> Path:
    """The machine-local folder the engine already uses for session cookies."""
    try:
        from platform_paths import state_dir  # type: ignore

        return Path(state_dir())
    except Exception:  # noqa: BLE001 - never a failure here
        return Path(os.path.expanduser("~")) / ".savezone"


def _app_dir() -> Path:
    try:
        return Path(sys.executable).resolve().parent
    except Exception:  # noqa: BLE001
        return Path.cwd()


def runtime_dir() -> Path:
    return _state_dir() / "js-runtime"


def candidates():
    """Every place a runtime may already be, best first, as (name, path)."""
    bundled = runtime_dir()
    app = _app_dir()
    for name in RUNTIME_ORDER:
        for folder in (app, bundled, bundled / "deno"):
            exe = folder / _exe(name)
            if exe.is_file():
                yield name, exe
    for name in RUNTIME_ORDER:
        which = shutil.which(_exe(name))
        if which:
            yield name, Path(which)


def parse_version(text: str) -> tuple:
    """The first dotted number in a runtime's version line, as a tuple."""
    import re

    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(text or ""))
    if not match:
        return ()
    parts = [int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)]
    return tuple(parts)


def probe(path: Path) -> str | None:
    """The version line a runtime prints, or None when it will not run."""
    try:
        result = subprocess.run(
            [str(path), "--version"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (result.stdout or result.stderr or "").strip().splitlines()
    return text[0].strip() if text else None


def _acceptable(name: str, version_text: str | None) -> bool:
    if not version_text:
        return False
    got = parse_version(version_text)
    want = MIN_VERSIONS.get(name, ())
    return bool(got) and got >= want


def find_runtime(refresh: bool = False) -> dict | None:
    """The runtime yt-dlp should use, or None. Cached until refresh."""
    global _found, _found_checked
    with _lock:
        if _found_checked and not refresh:
            return _found
    found = None
    for name, path in candidates():
        version = probe(path)
        if _acceptable(name, version):
            found = {"name": name, "path": str(path), "version": version}
            break
    with _lock:
        _found = found
        _found_checked = True
    return found


def js_runtimes_opts() -> dict:
    """The ``js_runtimes`` value for a YoutubeDL options dict, or {}."""
    found = find_runtime()
    if not found:
        return {}
    return {found["name"]: {"path": found["path"]}}


def ejs_version() -> str | None:
    """The installed yt-dlp-ejs (challenge scripts) version, if any."""
    try:
        import yt_dlp_ejs  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    for candidate in (
        getattr(yt_dlp_ejs, "__version__", None),
        getattr(getattr(yt_dlp_ejs, "_version", None), "__version__", None),
        getattr(yt_dlp_ejs, "_version", None),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return "installed"


def remote_components_opts() -> list:
    """Where yt-dlp may fetch the challenge scripts when they are not local.

    A pip install without the ``default`` extra has no ``yt_dlp_ejs``; asking
    yt-dlp to fetch the scripts from GitHub covers that case without the user
    installing anything. It costs one network fetch and only happens when the
    package is genuinely missing.
    """
    if ejs_version():
        return []
    return ["ejs:github"]


def download_state() -> dict:
    return dict(_download_state)


def download_enabled() -> bool:
    """Is the engine allowed to fetch a JavaScript runtime at all?

    Saying no is a documented switch, not a hidden one:
    SAVEZONE_NO_JS_RUNTIME_DOWNLOAD=1 in the environment (or the same key set
    to a true value in the engine's settings.json). With it set the engine
    downloads nothing, runs on whatever runtime it can find, and says plainly
    that YouTube's challenge scripts may fail without one.
    """
    if os.environ.get("SAVEZONE_NO_JS_RUNTIME_DOWNLOAD", "").strip() not in ("", "0", "false", "False"):
        return False
    try:
        from platform_paths import settings_dir  # type: ignore

        settings = Path(settings_dir()) / "settings.json"
        data = json.loads(settings.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - no settings file means the default
        return True
    return bool(data.get("js_runtime_download", True))


def ensure_runtime(log=None, allow_download: bool = True) -> dict | None:
    """Return a usable runtime, downloading the pinned Deno once when there is none."""
    found = find_runtime()
    if found:
        return found
    if not allow_download:
        return None
    if not download_enabled():
        _set_state(
            "disabled",
            "downloading a JavaScript runtime is turned off "
            "(SAVEZONE_NO_JS_RUNTIME_DOWNLOAD=1 or js_runtime_download in settings.json)",
        )
        if log:
            log(
                "no JavaScript runtime was downloaded, because that is turned off; "
                "YouTube's challenge scripts may fail without one"
            )
        return None
    asset = DENO_ASSETS.get((platform.system(), platform.machine()))
    if not asset:
        _set_state("unavailable", f"no Deno build for {platform.system()} {platform.machine()}")
        return None
    url = DENO_DOWNLOAD_URL.format(version=DENO_VERSION, asset=asset)
    expected = DENO_SHA256.get(asset, "")
    size_mb = DENO_SIZE_MB.get(asset)
    with _lock:
        if _download_state.get("state") == "downloading":
            return None
        _download_state.update(
            {"state": "downloading", "detail": f"Deno {DENO_VERSION} from github.com/denoland/deno", "at": time.time()}
        )
    if log:
        log(
            f"downloading Deno {DENO_VERSION} for YouTube's challenge scripts, "
            f"{size_mb or '?'} MB from {url} (sha256 pinned; set "
            f"SAVEZONE_NO_JS_RUNTIME_DOWNLOAD=1 to refuse)"
        )
    try:
        data = _fetch(url)
        got = hashlib.sha256(data).hexdigest()
        if expected and got != expected:
            raise RuntimeError(
                "the Deno archive does not match its pinned checksum "
                f"({got[:16]}... instead of {expected[:16]}...), so nothing was installed"
            )
        if log:
            log(f"Deno {DENO_VERSION} downloaded: {len(data)} bytes, checksum matches")
        target = runtime_dir()
        target.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(target)
        exe = target / _exe("deno")
        if not exe.is_file():
            raise RuntimeError("the archive had no deno binary")
        try:
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass
        version = probe(exe)
        if not _acceptable("deno", version):
            raise RuntimeError(f"the downloaded runtime did not run ({version or 'no output'})")
        found = find_runtime(refresh=True)
        _set_state("done", version)
        if log:
            log(f"JavaScript runtime ready: {version}")
        return found
    except Exception as exc:  # noqa: BLE001 - the engine works without it
        _set_state("failed", str(exc)[:200])
        if log:
            log(f"could not get a JavaScript runtime: {exc}")
        return None


def ensure_runtime_in_background(log=None) -> threading.Thread:
    thread = threading.Thread(
        target=ensure_runtime, kwargs={"log": log}, name="savezone-js-runtime", daemon=True
    )
    thread.start()
    return thread


def _set_state(state: str, detail: str | None) -> None:
    with _lock:
        _download_state.update({"state": state, "detail": detail, "at": time.time()})


def _fetch(url: str) -> bytes:
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "SaveZone"})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_S) as response:  # noqa: S310
        return response.read()


def describe() -> dict:
    """What the Diagnostics panel shows about the runtime."""
    found = find_runtime()
    return {
        "found": bool(found),
        "name": found["name"] if found else None,
        "path": found["path"] if found else None,
        "version": found["version"] if found else None,
        "ejs": ejs_version(),
        "download": download_state(),
        "minimum": {name: ".".join(str(p) for p in ver) for name, ver in MIN_VERSIONS.items()},
    }
