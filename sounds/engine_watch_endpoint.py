"""Removed from server.py in 1.9.19: the long-poll the download chime used.

Paste it back above @app.get("/downloads/status") and the extension side
follows. See sounds/README.md."""

DOWNLOAD_WATCH_MAX_TIMEOUT = 30.0


def _finished_downloads_since(since: float) -> tuple[list[dict], int]:
    """Downloads that reached a terminal state after `since`."""
    with _downloads_lock:
        finished = []
        for dl_id, download in ACTIVE_DOWNLOADS.items():
            completed = float(download.get("completedTime") or 0)
            if download.get("state") in TERMINAL_DOWNLOAD_STATES and completed > since:
                finished.append({
                    "id": dl_id,
                    "name": download.get("name"),
                    "state": download.get("state"),
                    "completedTime": completed,
                })
        active = sum(
            1 for download in ACTIVE_DOWNLOADS.values()
            if download.get("state") not in TERMINAL_DOWNLOAD_STATES
        )
    return finished, active


@app.get("/downloads/watch")
def watch_downloads(
    since: float = 0.0,
    timeout: float = 25.0,
    x_savezone_auth: str | None = Header(default=None),
):
    """Hold the request open until a download finishes.

    The popup can be closed and a service worker sleeps between events, so the
    extension's background holds this open: the pending request keeps it awake
    and the answer arrives the moment a download reaches a terminal state.
    `now` is the watermark the caller sends back as `since`, so one completion
    is reported once and an empty window costs one timeout, not a hot loop.
    """
    require_auth(x_savezone_auth)
    deadline = time.time() + max(1.0, min(timeout, DOWNLOAD_WATCH_MAX_TIMEOUT))
    while True:
        finished, active = _finished_downloads_since(since)
        now = time.time()
        if finished or now >= deadline:
            return {"finished": finished, "active": active, "now": now, "timeout": not finished}
        time.sleep(0.4)


