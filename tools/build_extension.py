"""Build a clean load-unpacked folder from the extension source files.

The Python runtime, tests, logs and packaging files must never be loaded as
part of the extension. Run this after editing the extension sources.
"""
from pathlib import Path
import json
import re
import shutil

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "extension"
FILES = [
    "manifest.json", "background.js", "remote_audio.js", "player_support.js", "playback_speed.js", "offscreen.html", "offscreen.js", "content.js", "download_names.js",
    "popup.html", "popup.css", "popup.js", "i18n.js", "advanced.html", "advanced.css", "advanced.js", "session_cookies.js",
    "update_check.js",
    "detect.js", "autodetect.js",
]
FOLDERS = ["icons", "player"]


def build(destination: Path | None = None) -> Path:
    dest = destination or ROOT / "dist" / "extension"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for name in FILES:
        shutil.copy2(SOURCE / name, dest / name)
    for name in FOLDERS:
        shutil.copytree(SOURCE / name, dest / name, dirs_exist_ok=True)
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    expected = [manifest["background"]["service_worker"], manifest["action"]["default_popup"]]
    expected += ["offscreen.html", "offscreen.js"]
    expected += [name for entry in manifest["content_scripts"] for name in entry["js"]]
    expected += list(manifest["icons"].values())
    # Pages name their own scripts; a file that is loaded but not copied shows
    # up as a silent 404 at run time, so the build checks them too.
    for page in ("popup.html", "advanced.html"):
        expected += re.findall(r'<script src="([^"]+)"', (dest / page).read_text(encoding="utf-8"))
    for name in expected:
        if not (dest / name).is_file():
            raise RuntimeError(f"Missing extension resource: {name}")
    print(f"Extension {manifest['version']} ready: {dest}")
    return dest


if __name__ == "__main__":
    build()
