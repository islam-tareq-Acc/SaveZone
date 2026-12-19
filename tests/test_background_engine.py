"""Background engine start: native host protocol, launchers, branding, license."""
import json
import struct
import subprocess
import sys
import re
from pathlib import Path

from tests.paths import ENGINE, ROOT, WINDOWS


def host_call(message, env_extra=None):
    import os
    env = {**os.environ, **(env_extra or {})}
    raw = json.dumps(message).encode()
    out = subprocess.run([sys.executable, "-B", str(ENGINE / "native_host.py")],
                         input=struct.pack("<I", len(raw)) + raw, capture_output=True, env=env, timeout=30)
    (length,) = struct.unpack("<I", out.stdout[:4])
    return json.loads(out.stdout[4:4 + length])


def test_host_rejects_unknown_command():
    assert host_call({"cmd": "rm -rf"})["ok"] is False


def test_host_status_reports_not_running(tmp_path):
    reply = host_call({"cmd": "status"}, {"SAVEZONE_DATA_DIR": str(tmp_path)})
    assert reply["ok"] is True and isinstance(reply["running"], bool)


def test_manifest_key_gives_the_id_registered_in_powershell():
    import base64, hashlib
    manifest = json.loads((ROOT / "src" / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert "nativeMessaging" in manifest["permissions"]
    der = base64.b64decode(manifest["key"])
    ext_id = "".join(chr(ord("a") + int(c, 16)) for c in hashlib.sha256(der).hexdigest()[:32])
    ps = (WINDOWS / "windows.ps1").read_text(encoding="utf-8")
    assert f"$ExtensionId = '{ext_id}'" in ps


def test_windows_files_are_crlf_and_background_is_windowless():
    for name in ["FIRST_RUN_Brave.cmd", "START_SaveZone.cmd", "START_Visible_Debug.cmd", "DISABLE_AutoStart_Completely.cmd", "native_host.bat"]:
        data = (WINDOWS / name).read_bytes()
        assert b"\r\n" in data and not re.search(rb"(?<!\r)\n", data), name
    vbs = (WINDOWS / "hidden_launcher.vbs").read_text(encoding="utf-8")
    assert "pythonw.exe" in vbs and ", 0, False" in vbs
    ps = (WINDOWS / "windows.ps1").read_text(encoding="utf-8")
    assert "Background" in ps and "wscript.exe" in ps and "Register-NativeHost" in ps
    first = (WINDOWS / "FIRST_RUN_Brave.cmd").read_text(encoding="utf-8")
    assert "-Action RegisterHost" in first and "-Action Background" in first
    assert "-Action Install" not in first and "Keep this window open" not in first


def test_attribution_and_license_preserved():
    assert "Copyright (c) 2026 Abdelrahman Zaki" in (ROOT / "LICENSE").read_text(encoding="utf-8")
    notice = (ROOT / "NOTICE.txt").read_text(encoding="utf-8")
    assert "Abdelrahman Zaki" in notice and "MIT" in notice
    html = (ROOT / "src" / "extension" / "popup.html").read_text(encoding="utf-8")
    assert "https://www.linkedin.com/in/islam-tareq-acc" in html and "Abdelrahman Zaki" in html


def test_supervisor_survives_pythonw_without_stdio(tmp_path):
    code = ("import sys,os; sys.stdout=None; sys.stderr=None; sys.path.insert(0,%r);"
            "import windows_supervisor as s; print('ok'); sys.stdout.write('x')" % str(ENGINE))
    # Re-import path: module-level guard must replace None stdio.
    code = ("import sys; sys.stdout=None; sys.stderr=None; sys.path.insert(0, %r)\n"
            "import windows_supervisor\n"
            "assert sys.stdout is not None and sys.stderr is not None\n"
            "print('fine')\n" % str(ENGINE))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30)
    assert out.returncode == 0, out.stderr


def test_signin_start_is_optional_and_full_disable_exists():
    ps = (WINDOWS / "windows.ps1").read_text(encoding="utf-8")
    assert "'DisableAll'" in ps and "'RegisterHost'" in ps
    # Install (sign-in shortcut) is only reached from the optional ENABLE file.
    for p in WINDOWS.glob("*.cmd"):
        uses = "-Action Install" in p.read_text(encoding="utf-8")
        assert uses == (p.name == "ENABLE_StartAtLogin.cmd"), p.name


def test_powershell_host_keys_are_separate_array_elements():
    """Real Windows failure: 'a' + $x, 'b' + $x became ONE path (comma binds tighter than +)."""
    ps = (WINDOWS / "windows.ps1").read_text(encoding="utf-8")
    block = ps[ps.index("$HostKeys = @("):ps.index("function Wait-Engine")]
    lines = [l.strip() for l in block.splitlines() if l.strip().startswith(("(", "'"))]
    assert len(lines) == 3, lines
    for line in lines:
        assert re.fullmatch(r"\('HKCU:[^']+' \+ \$HostName\),?", line), line
    # Generic guard: no array element line may end with "+ $var," unparenthesized.
    for number, line in enumerate(ps.splitlines(), 1):
        stripped = line.strip()
        assert not re.search(r"'\s*\+\s*\$\w+\s*,\s*$", stripped) or stripped.startswith("("), (number, line)
