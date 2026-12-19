"""Native messaging host: lets the SaveZone extension start the local engine
in the background (no window) when it is offline. Standard library only.

Protocol: 4-byte little-endian length + UTF-8 JSON, on stdin/stdout.
Commands: {"cmd": "start"} and {"cmd": "status"}. Nothing else is accepted,
and the only thing it can ever do is start the SaveZone supervisor.
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import windows_supervisor as sup  # noqa: E402

PORT = 18743


def read_message():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("<I", raw)
    if length > 65536:
        return None
    return json.loads(sys.stdin.buffer.read(length).decode("utf-8"))


def send_message(value: dict) -> None:
    data = json.dumps(value).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
    sys.stdout.buffer.flush()


def engine_python(state_dir: Path) -> str:
    if os.name == "nt":
        pyw = state_dir / "runtime" / "Scripts" / "pythonw.exe"
        if pyw.exists():
            return str(pyw)
    return sys.executable


def running() -> bool:
    return bool(sup.probe_health(PORT)["ok"])


def start_engine() -> dict:
    if running():
        return {"ok": True, "running": True, "already": True}
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL, "cwd": str(HERE), "close_fds": True}
    if os.name == "nt":
        state_dir = sup.default_state_dir()
        cmd = [engine_python(state_dir), "-B", str(HERE / "windows_supervisor.py"),
               "run", "--state-dir", str(state_dir), "--service", "--port", str(PORT)]
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                                   | subprocess.CREATE_NO_WINDOW)
    else:
        # Linux and macOS use the shell wrapper: it runs the pre-flight, starts
        # uvicorn, forks its supervisor, and returns once the engine answers.
        cmd = ["/bin/bash", str(HERE.parent.parent / "launchers" / "linux" / "run_engine.sh")]
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
    except OSError as exc:
        return {"ok": False, "reason": f"could not start: {exc}"}
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if running():
            return {"ok": True, "running": True, "started": True}
        time.sleep(0.4)
    return {"ok": False, "reason": "started but did not answer in time (see engine.log)"}


def main() -> int:
    try:
        message = read_message()
        if not isinstance(message, dict):
            return 1
        cmd = message.get("cmd")
        if cmd == "start":
            send_message(start_engine())
        elif cmd == "status":
            send_message({"ok": True, "running": running()})
        else:
            send_message({"ok": False, "reason": "unknown command"})
    except Exception as exc:  # never leave the browser waiting silently
        try:
            send_message({"ok": False, "reason": f"{type(exc).__name__}: {exc}"})
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
