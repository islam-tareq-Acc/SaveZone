"""Local engine supervisor. Standard library only; Windows is the primary target.

Never kills a listener it did not start. Stop requests target a random instance ID.
The same module runs on Linux for automated lifecycle tests.
"""
from __future__ import annotations

import argparse
import collections

import engine_restart
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
import uuid

PROJECT_DIR = Path(__file__).resolve().parent

# pythonw.exe (background mode) has no console: stdout/stderr are None.
for _name in ("stdout", "stderr"):
    _stream = getattr(sys, _name)
    if _stream is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))
    elif hasattr(_stream, "reconfigure"):
        # Windows may use a legacy code page (cp1252): a non-ASCII state dir
        # or message must never crash the launcher with UnicodeEncodeError.
        try:
            _stream.reconfigure(errors="replace")
        except (OSError, ValueError):
            pass


def default_state_dir() -> Path:
    if os.environ.get("SAVEZONE_DATA_DIR"):
        return Path(os.environ["SAVEZONE_DATA_DIR"]).expanduser().resolve()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "SaveZone"
    return Path.home() / ".local/state/savezone"


class InstanceLock:
    """OS-released lock, including when the supervisor crashes."""

    def __init__(self, path: Path):
        self.path = path
        self.file = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+b")
        self.file.seek(0, os.SEEK_END)
        if not self.file.tell():
            self.file.write(b"0")
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.file.close()
            self.file = None
            return False

    def release(self) -> None:
        if self.file is None:
            return
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file, fcntl.LOCK_UN)
        self.file.close()
        self.file = None


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, value: dict) -> None:
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def probe_port(port: int) -> dict:
    """Only a successful connect proves that a listener is present.

    Windows timeout/would-block errors are inconclusive, not port conflicts.
    uvicorn's bind is authoritative when the connect probe is inconclusive.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            code = sock.connect_ex(("127.0.0.1", port))
        state = "listening" if code == 0 else ("refused" if code in (111, 61, 10061) else "unknown")
        return {"state": state, "connect_code": code}
    except OSError as exc:
        return {"state": "unknown", "error": str(exc), "error_type": type(exc).__name__}


def port_is_free(port: int) -> bool | None:
    state = probe_port(port)["state"]
    return False if state == "listening" else (True if state == "refused" else None)


def probe_health(port: int) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/ping", timeout=2) as response:
            status = response.status
            raw = response.read(8192)
        result = json.loads(raw)
        if not isinstance(result, dict):
            return {"ok": False, "http_status": status, "error": "Expected a JSON object"}
        valid = result.get("status") == "ok" and result.get("engine") == "savezone"
        return {"ok": valid, "http_status": status, "response": result,
                "error": None if valid else "Listener is not the expected SaveZone engine"}
    except (OSError, ValueError, AttributeError, urllib.error.URLError) as exc:
        return {"ok": False, "error_type": type(exc).__name__, "error": str(exc)}


def health(port: int, instance: str | None = None) -> dict:
    probe = probe_health(port)
    result = probe.get("response", {}) if probe["ok"] else {}
    if instance is not None and result.get("instance") != instance:
        return {}
    return result


def request_stop(state_dir: Path) -> int:
    lock = InstanceLock(state_dir / "supervisor.lock")
    if lock.acquire():
        lock.release()
        print("SaveZone is not running under this launcher. No other process was stopped.")
        return 0
    state = read_json(state_dir / "runtime.json")
    if not state.get("instance"):
        print("The launcher is still starting. Wait a moment and run STOP again.")
        return 1
    write_json(state_dir / "stop.json", {"instance": state["instance"]})
    for _ in range(80):
        if lock.acquire():
            lock.release()
            print("SaveZone stopped.")
            return 0
        time.sleep(0.25)
    print("Stop requested, but shutdown is not confirmed. Check supervisor.log.")
    return 1


def stop_child(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(process.pid, signal.SIGINT)
        process.wait(timeout=12)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    # This PID belongs to our still-running child, never to a port lookup.
    if process.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           check=False, capture_output=True)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def rotate_engine_log(path: Path, max_bytes: int = 10 * 1024 * 1024) -> None:
    # Only called between child processes, so Windows has no open writer.
    if not path.exists() or path.stat().st_size < max_bytes:
        return
    for number in range(4, 0, -1):
        src = path.with_name(f"{path.name}.{number}")
        if src.exists():
            src.replace(path.with_name(f"{path.name}.{number + 1}"))
    path.replace(path.with_name(f"{path.name}.1"))


def run(state_dir: Path, port: int, service: bool = False) -> int:
    state_dir.mkdir(parents=True, exist_ok=True)
    lock = InstanceLock(state_dir / "supervisor.lock")
    if not lock.acquire():
        print("SaveZone is already running. Use launchers/windows/STOP_SaveZone.cmd to stop it.")
        return 2
    logger = logging.getLogger(f"savezone.{os.getpid()}")
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(state_dir / "supervisor.log", maxBytes=2 * 1024 * 1024,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    child = None
    instance = uuid.uuid4().hex
    state = {"instance": instance, "supervisor_pid": os.getpid(), "engine_pid": None,
             "project": str(PROJECT_DIR), "port": port, "started_at": time.time()}
    restart_times: collections.deque[float] = collections.deque()
    stop_path = state_dir / "stop.json"
    runtime_path = state_dir / "runtime.json"

    def stopping() -> bool:
        return read_json(stop_path).get("instance") == instance

    def wait_or_stop(seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if stopping():
                return True
            time.sleep(0.25)
        return stopping()

    try:
        if port_is_free(port) is False:
            print(f"Port {port} is already in use. No existing process was stopped.")
            logger.error("Port %s occupied at startup", port)
            return 3
        write_json(runtime_path, state)
        print(f"Starting SaveZone on http://127.0.0.1:{port}", flush=True)
        print(f"Logs: {state_dir}", flush=True)
        while not stopping():
            if port_is_free(port) is False:
                logger.error("Port taken by another process; refusing to restart")
                print("Port is occupied. Stop the conflicting program and try again.")
                return 3
            rotate_engine_log(state_dir / "engine.log")
            env = os.environ.copy()
            env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1",
                       ENGINE_MODE="service" if service else "manual",
                       # The engine restarts itself only when something brings
                       # it back. This is that promise, and the only proof it
                       # accepts.
                       SAVEZONE_SUPERVISED="1",
                       SAVEZONE_INSTANCE_ID=instance)
            kwargs = {"start_new_session": True}
            child_python = sys.executable
            if os.name == "nt":
                # Never show a console window for the engine, even when launched hidden.
                kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
                if child_python.lower().endswith("pythonw.exe"):
                    child_python = child_python[:-len("pythonw.exe")] + "python.exe"
            with (state_dir / "engine.log").open("a", encoding="utf-8") as engine_log:
                # Install a recorded update here, in a process that has not
                # imported yt-dlp, before the child that will import it exists.
                try:
                    subprocess.run(
                        [child_python, "-B", str(PROJECT_DIR / "preflight_install.py")],
                        cwd=PROJECT_DIR, env=env, stdout=engine_log,
                        stderr=subprocess.STDOUT, timeout=900, check=False)
                except Exception as exc:  # noqa: BLE001 - the engine must still start
                    logger.warning("Pre-flight install did not run: %r", exc)
                child = subprocess.Popen(
                    [child_python, "-B", "-m", "uvicorn", "server:app", "--host", "127.0.0.1",
                     "--port", str(port), "--no-access-log", "--timeout-graceful-shutdown", "8"],
                    cwd=PROJECT_DIR, env=env, stdout=engine_log, stderr=subprocess.STDOUT, **kwargs)
                state["engine_pid"] = child.pid
                write_json(runtime_path, state)
                logger.info("Engine child started: %s", child.pid)
                deadline = time.monotonic() + 30
                ready = False
                while child.poll() is None and time.monotonic() < deadline and not stopping():
                    if health(port, instance):
                        ready = True
                        break
                    time.sleep(0.25)
                if ready:
                    print("READY. Stop with Ctrl+C (if this window is visible) or launchers/windows/STOP_SaveZone.cmd.", flush=True)
                    logger.info("Engine ready")
                    (state_dir / "engine.alert").unlink(missing_ok=True)
                    failures = 0
                    next_health = time.monotonic() + 15
                    while child.poll() is None and not stopping():
                        if time.monotonic() >= next_health:
                            failures = 0 if health(port, instance) else failures + 1
                            next_health = time.monotonic() + 15
                            if failures >= 3:
                                logger.error("Three consecutive health failures")
                                break
                        time.sleep(0.25)
                stop_child(child)
                planned = (child is not None
                           and child.returncode == engine_restart.RESTART_EXIT_CODE)
                child = None
            if stopping():
                break
            if planned:
                # It asked to come back on a new downloader. Not a crash: no
                # backoff, no count against the limit, and wait for the port
                # the old process is still closing.
                logger.info("Engine restarted itself (exit %s); bringing it back",
                            engine_restart.RESTART_EXIT_CODE)
                print("Engine is restarting itself to finish an update...", flush=True)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and port_is_free(port) is False:
                    time.sleep(0.25)
                continue
            now = time.monotonic()
            while restart_times and now - restart_times[0] > 3600:
                restart_times.popleft()
            if len(restart_times) >= 5:
                write_json(state_dir / "engine.alert", {"reason": "restart_limit_exceeded", "time": time.time()})
                logger.error("Restart limit exceeded")
                print("Engine could not stay running. Run DIAGNOSE_Windows.cmd and check engine.log.")
                return 4
            restart_times.append(now)
            delay = min(2 ** len(restart_times), 30)
            logger.warning("Restart %s in %ss", len(restart_times), delay)
            print(f"Engine stopped unexpectedly. Restarting in {delay}s...", flush=True)
            if wait_or_stop(delay):
                break
        return 0
    except KeyboardInterrupt:
        logger.info("Keyboard stop requested")
        return 0
    except Exception:
        logger.exception("Supervisor failed")
        traceback.print_exc()
        print("Launcher failed. See supervisor.log for details.", file=sys.stderr)
        return 1
    finally:
        if child is not None:
            stop_child(child)
        if read_json(runtime_path).get("instance") == instance:
            runtime_path.unlink(missing_ok=True)
        if read_json(stop_path).get("instance") == instance:
            stop_path.unlink(missing_ok=True)
        lock.release()
        handler.close()
        logger.removeHandler(handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="SaveZone local engine supervisor")
    parser.add_argument("action", choices=["run", "stop", "doctor"], nargs="?", default="run")
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    parser.add_argument("--port", type=int, default=18743)
    parser.add_argument("--service", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    if args.action == "stop":
        return request_stop(args.state_dir)
    if args.action == "doctor":
        probe = probe_health(args.port)
        print(json.dumps({"health_probe": probe, "tcp_probe": probe_port(args.port),
                          "runtime": read_json(args.state_dir / "runtime.json")}, indent=2))
        print("For listener identity and recent logs, run SAVEZONE_REPORT.cmd.")
        return 0 if probe["ok"] else 1
    return run(args.state_dir, args.port, args.service)


if __name__ == "__main__":
    raise SystemExit(main())
