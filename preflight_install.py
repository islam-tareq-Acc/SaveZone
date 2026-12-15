"""Install a recorded downloader update before anything imports yt-dlp.

The launchers run this before they start the engine, and again before every
restart they perform. That ordering is the whole point: the files on disk are
swapped while no process that has loaded yt-dlp exists, so the mixed state of
an old core in memory against new files on disk cannot happen at all.

It also holds the install marker for as long as it runs, so an engine started
at the same moment closes its yt-dlp routes instead of serving against a
half-swapped install.

This file must never import yt_dlp, directly or through anything it imports.
engine_updates only uses the standard library, and the test suite proves that
yt_dlp is absent from sys.modules while the install runs.

A failure is not fatal: the engine still starts, on the old version, and the
state says install_failed with the reason.
"""
from __future__ import annotations

import os
import sys
import time

import engine_updates


def main() -> int:
    if "yt_dlp" in sys.modules:
        # The whole point is that this never runs next to a loaded yt_dlp. If
        # it ever does, installing would recreate the mixed state the review
        # objected to, so it refuses and lets the engine start on what it has.
        print("SaveZone: refusing to install with yt-dlp already loaded", flush=True)
        return 0
    return install_pending()


def remove_own_marker(marker) -> None:
    """Remove the install marker only when this process wrote it."""
    try:
        lines = marker.read_text(encoding="utf-8").splitlines()
        owner = int(lines[2].strip()) if len(lines) > 2 else 0
    except (OSError, ValueError):
        return
    if owner != os.getpid():
        return
    try:
        marker.unlink()
    except OSError:
        pass


def install_pending() -> int:
    """The install itself, so it can be exercised without the guard."""
    target = engine_updates.pending_install_version()
    if not target:
        return 0
    ready, left = engine_updates.install_retry_ready()
    if not ready:
        print(
            f"SaveZone: not retrying {target} for another {int(left // 60)} minutes "
            "after the last attempt failed",
            flush=True,
        )
        return 0
    # The lock comes first. A second launcher waits here for the first install
    # to finish; it never writes the marker, starts the engine and serves
    # yt-dlp routes while files are being swapped. apply_pending_install()
    # re-enters this same-thread lock, so the install stays under it.
    with engine_updates.install_lock():
        print(f"SaveZone: installing downloader {target} before the engine starts", flush=True)
        marker = engine_updates.settings_dir() / "installing"
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(
                f"{target}\n{time.time()}\n{os.getpid()}", encoding="utf-8"
            )
        except OSError:
            marker = None
        try:
            outcome = engine_updates.apply_pending_install()
        finally:
            if marker is not None:
                remove_own_marker(marker)
    status = outcome.get("status")
    if status == "updated":
        print(f"SaveZone: downloader {target} installed", flush=True)
        # The new files are in place and nothing has loaded them yet, so there
        # is nothing left to restart for.
        engine_updates.clear_pending_restart_on_start()
    elif status == "nothing":
        print("SaveZone: nothing was left to install", flush=True)
    else:
        reason = outcome.get("reason") or status
        print(
            f"SaveZone: could not install {target} ({reason}); "
            "starting on the version that already works",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
