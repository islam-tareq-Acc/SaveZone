"""The native messaging host must answer or exit cleanly, never hang the browser."""
import json
import struct
import subprocess
import sys
from pathlib import Path

import native_host

ROOT = Path(__file__).resolve().parent.parent
HOST = ROOT / "native_host.py"


def frame(payload) -> bytes:
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return struct.pack("<I", len(data)) + data


def run_host(stdin_bytes: bytes, timeout: int = 30):
    return subprocess.run([sys.executable, str(HOST)], input=stdin_bytes,
                          capture_output=True, timeout=timeout)


def read_frame(stdout: bytes):
    assert len(stdout) >= 4, "the host sent nothing back"
    (length,) = struct.unpack("<I", stdout[:4])
    return json.loads(stdout[4:4 + length].decode("utf-8"))


def test_unknown_command_gets_an_answer_not_a_hang():
    result = run_host(frame({"cmd": "delete_everything"}))
    assert result.returncode == 0
    assert read_frame(result.stdout) == {"ok": False, "reason": "unknown command"}


def test_status_answers_even_with_no_engine_running():
    result = run_host(frame({"cmd": "status"}))
    assert result.returncode == 0
    body = read_frame(result.stdout)
    assert body["ok"] is True and "running" in body


def test_malformed_json_gets_an_error_frame():
    result = run_host(frame(b"{not json"))
    assert result.returncode == 1
    body = read_frame(result.stdout)
    assert body["ok"] is False and "JSON" in body["reason"]


def test_oversized_frame_is_refused():
    result = run_host(struct.pack("<I", 70_000) + b"x" * 10)
    assert result.returncode == 1
    assert result.stdout == b""


def test_truncated_frame_is_refused():
    result = run_host(b"\x10\x00")
    assert result.returncode == 1
    assert result.stdout == b""


def test_empty_input_exits_quietly():
    result = run_host(b"")
    assert result.returncode == 1
    assert result.stdout == b""


def test_start_engine_reports_a_failed_launch(monkeypatch):
    monkeypatch.setattr(native_host, "running", lambda: False)

    def boom(*args, **kwargs):
        raise OSError("pythonw.exe is missing")

    monkeypatch.setattr(native_host.subprocess, "Popen", boom)
    body = native_host.start_engine()
    assert body["ok"] is False
    assert "could not start" in body["reason"]


def test_start_engine_gives_up_instead_of_waiting_forever(monkeypatch):
    monkeypatch.setattr(native_host, "running", lambda: False)
    monkeypatch.setattr(native_host.subprocess, "Popen", lambda *a, **k: None)
    ticks = iter(range(0, 100_000, 10))
    monkeypatch.setattr(native_host.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(native_host.time, "sleep", lambda _s: None)
    body = native_host.start_engine()
    assert body["ok"] is False
    assert "did not answer in time" in body["reason"]


def test_start_engine_reuses_an_engine_that_is_already_up(monkeypatch):
    monkeypatch.setattr(native_host, "running", lambda: True)
    assert native_host.start_engine() == {"ok": True, "running": True, "already": True}


def test_main_answers_a_start_command(monkeypatch):
    sent = []
    monkeypatch.setattr(native_host, "read_message", lambda: {"cmd": "start"})
    monkeypatch.setattr(native_host, "start_engine", lambda: {"ok": True, "running": True, "started": True})
    monkeypatch.setattr(native_host, "send_message", sent.append)
    assert native_host.main() == 0
    assert sent == [{"ok": True, "running": True, "started": True}]


def test_main_survives_a_broken_pipe(monkeypatch):
    monkeypatch.setattr(native_host, "read_message", lambda: {"cmd": "status"})
    monkeypatch.setattr(native_host, "running", lambda: True)

    def broken(_value):
        raise BrokenPipeError("browser closed the pipe")

    monkeypatch.setattr(native_host, "send_message", broken)
    assert native_host.main() == 1
