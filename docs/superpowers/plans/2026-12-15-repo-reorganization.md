# Repository Reorganization Implementation Plan

**Goal:** Move the 65 loose root files into clear folders — extension sources, engine, launchers, tools, docs — without changing any behaviour, keeping 614 pytest, 26 node suites and build 1.2.0 green after every task.

**Architecture:** Five sequential tasks, each a self-contained move with its references updated: (1) extension sources to `src/extension/` and the builder to `tools/` (build output becomes `dist/extension/`), (2) Python engine modules to `src/engine/`, (3) Linux/macOS/Windows launchers to `launchers/linux/` and `launchers/windows/`, (4) secondary docs and screenshots to `docs/`, (5) the e2e drivers to `tests/e2e/` plus a layout test. Tests read moved files through two small path modules (`tests/paths.js`, `tests/paths.py`) instead of guessing from `__dirname`/`__file__`.

**Tech Stack:** Chrome MV3 extension (vanilla JS), FastAPI engine (Python 3.10+), bash/PowerShell/cmd launchers, pytest + node test scripts, GitHub Actions (ubuntu + windows), Dockerfile for HF Spaces.

**Spec:** user request "The files is so distributed in the repo, could you write a plan to reorganize in a professional way?" and the survey of main `19d6b66` (614 pytest, 26 node suites, build "Extension 1.2.0"). Target tree:

```
README.md  README.en.md  PRIVACY.md  LICENSE  NOTICE.txt  AGENTS.md
.gitignore  .dockerignore  Dockerfile  pyproject.toml  uv.lock  pytest.ini  requirements-windows.txt
.github/workflows/...
src/extension/     manifest.json, *.js, *.html, *.css, icons/, player/   (all extension sources)
src/engine/        server.py engine_restart.py engine_updates.py js_runtime.py platform_paths.py
                   preflight_install.py native_host.py windows_supervisor.py windows_check.py
launchers/linux/   run_engine.sh start_audio_engine.sh native_host.sh
launchers/windows/ *.cmd *.ps1 *.bat *.vbs
tools/             build_extension.py
docs/              WINDOWS_CHANGES.md README_WINDOWS_AR.txt START_HERE_AR.html screenshots/
tests/             test_*.py test_*.js conftest.py mocks.py paths.py paths.js  e2e/
dist/extension/    build output (gitignored)
```

## Global Constraints

- Baseline on main `19d6b66`: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -q` → 614 passed; every `tests/test_*.js` with `node`; `python -B build_extension.py` → `Extension 1.2.0 ready`. Every task ends with that whole gate green.
- Pure move: no behaviour, version, dependency or copy changes (except path strings), no new features. MIT licence text untouched. Version stays 1.2.0.
- Use `git mv` for every moved file so history follows. One commit per task, subject plus Why / What / Tests body.
- Never touch `.zcode/` or `docs/superpowers/` (untracked plans). Never commit `dist/`.
- Do not move `README.md`, `README.en.md`, `PRIVACY.md`, `LICENSE`, `NOTICE.txt`, `AGENTS.md`, `pyproject.toml`, `uv.lock`, `pytest.ini`, `Dockerfile`, `requirements-windows.txt` — they stay at root. `tests/test_*.py|js` stay flat.
- Every Python run uses `PYTHONDONTWRITEBYTECODE=1` and `-B`; never leave `__pycache__`.
- Keep script behaviour identical: Linux/macOS venv, logs and lock files stay at the repo root; Windows runtime stays in `%LOCALAPPDATA%\SaveZone`. Service unit files (systemd, cron, launchd, Start shortcut) must point at `launchers/linux|windows/...` after Task 3.

## Review Focus

The failure modes a move can hide, each pinned to a task check:

1. **Python imports after the engine move** — pytest, `windows_supervisor.py` (`uvicorn server:app` with `cwd=PROJECT_DIR`), `run_engine.sh`, `start_audio_engine.sh`, `native_host.py` and the Dockerfile must all still resolve `server`, `engine_updates`, `platform_paths`, `preflight_install.py` (T2 gate + `test_platform_host.py`, `test_install_lock_and_marker.py`, `test_windows_runtime.py`).
2. **Build pipeline** — `tools/build_extension.py` reads `src/extension/`, writes `dist/extension/`; CI, Windows setup, the e2e driver and both READMEs load `dist/extension`; `.gitignore` ignores `dist/` and no longer ignores a source folder (T1 gate + `test_windows_runtime.py::test_extension_build_contains_only_extension_assets`).
3. **Windows launchers in a nested folder** — `windows.ps1` and the `.cmd` files must resolve the repo root from `launchers/windows/`, the registry native host entry must point at `launchers\windows\native_host.bat`, and the CI PowerShell parse step must glob the new folder (T3: every `test_background_engine.py` / `test_windows_runtime.py` assertion plus `windows-runtime.yml` path check).
4. **Linux/macOS launchers and the native host** — `start_audio_engine.sh --install-host` writes the manifest path `launchers/linux/native_host.sh`, `native_host.py` starts `launchers/linux/run_engine.sh`, service installs point at the new `run_engine.sh` (T3: `test_platform_host.py`, `test_install_lock_and_marker.py`).
5. **Stale readers of moved files** — 16 JS and ~12 Python tests plus docs read files by name; after each task every `grep -rln` hit for a moved name points at its new folder, and Task 5 adds a layout test that pins the root file set (T5: `tests/test_repo_layout.py`).

---

## Task 1: Extension sources into `src/extension/`, builder into `tools/`

**Files:**
- Create: `tests/paths.js`
- Move (git mv): `manifest.json`, `background.js`, `content.js`, `remote_audio.js`, `player_support.js`, `playback_speed.js`, `i18n.js`, `download_names.js`, `session_cookies.js`, `autodetect.js`, `detect.js`, `update_check.js`, `offscreen.html`, `offscreen.js`, `popup.html`, `popup.css`, `popup.js`, `advanced.html`, `advanced.css`, `advanced.js`, `icons/`, `player/` → `src/extension/`
- Move: `build_extension.py` → `tools/build_extension.py` (rewritten paths)
- Modify: `.gitignore`, `.github/workflows/ci.yml`, `.github/workflows/windows-runtime.yml`, `windows.ps1`, `FIRST_RUN_Brave.cmd`, `tests/e2e_sequence.js`, README.md, README.en.md, and every test that reads an extension file

**Interfaces:**
- Produces `tests/paths.js`: `module.exports = { root, extension, engine, linux, windows, docs }` where `extension = <root>/src/extension`, `engine = <root>/src/engine`, `linux = <root>/launchers/linux`, `windows = <root>/launchers/windows`, `docs = <root>/docs`.
- `tools/build_extension.build(destination: Path | None = None) -> Path`: default `ROOT / "dist" / "extension"`, copies from `ROOT / "src" / "extension"`, keeps the manifest/script resource checks.

- [x] **Step 1: Write `tests/paths.js` and switch the extension readers to it**

```javascript
const path = require('path');
const root = path.join(__dirname, '..');
module.exports = {
  root,
  extension: path.join(root, 'src', 'extension'),
  engine: path.join(root, 'src', 'engine'),
  linux: path.join(root, 'launchers', 'linux'),
  windows: path.join(root, 'launchers', 'windows'),
  docs: path.join(root, 'docs'),
};
```

Update these test files to `const { root, extension } = require('./paths');` and read extension files from `extension` (`root` stays for README/PRIVACY): `test_autodetect_background.js`, `test_autodetect_popup.js`, `test_context_guards.js`, `test_cookie_permissions.js`, `test_detect.js`, `test_engine_offline.js`, `test_engine_transport.js` (reads `content.js` inline), `test_i18n.js`, `test_navigation_refresh.js`, `test_new_messages.js`, `test_playback_speed.js`, `test_player_routing.js`, `test_player_support.js`, `test_stale_player.js` (leave its `server.py` read from `root` until Task 2), `test_tab_messaging.js`, `test_update_check.js`, `test_shortcuts.js` (READMEs stay at `root`). Also update `tests/test_alert.py` (`popup.js`) and the Python extension readers listed in the target (`test_background_engine.py`, `test_windows_runtime.py`, `test_inventory_fixes.py`, `test_link_block.py`, `test_live_stream_handling.py`, `test_player_support.py`, `test_playlist_formats.py`, `test_runtime_errors_background.py`, `test_runtime_errors_popup.py`, `test_session_cookies.py`, `test_youtube_clients.py`, `test_youtube_playback_recovery.py`) wherever they read an extension file by name. Find all with:
`grep -rnE "(popup\.(js|html|css)|advanced\.(js|html)|content\.js|background\.js|i18n\.js|manifest\.json|offscreen\.(html|js)|remote_audio\.js|player_support\.js|playback_speed\.js|download_names\.js|session_cookies\.js|autodetect\.js|detect\.js|update_check\.js)" tests/`
Only file reads/joins change; assertions about strings inside the files stay as they are.

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_update_check.js; python -B -m pytest tests/test_windows_runtime.py -q`
Expected: FAIL opening `src/extension/...`.

- [x] **Step 3: Move the files and update the builder and callers**

`git mv` every listed file into `src/extension/`; `git mv build_extension.py tools/build_extension.py`. In `tools/build_extension.py`:
```python
ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "extension"
```
copy each entry of `FILES`/`FOLDERS` from `SOURCE` to `dest`, default `dest = ROOT / "dist" / "extension"`, keep the `expected` resource checks reading `dest`.

Update:
- `.gitignore`: replace `extension/` with `dist/`.
- `.github/workflows/ci.yml` and `windows-runtime.yml`: `python -B tools/build_extension.py`.
- `windows.ps1`: `Join-Path $Project 'tools\build_extension.py'`; existence check `dist\extension\manifest.json`; `FIRST_RUN_Brave.cmd`: `tools\build_extension.py` and `dist\extension\manifest.json`, `explorer.exe "…\dist\extension"`.
- `tests/e2e_sequence.js`: the `Extensions.loadUnpacked` path and the hardcoded built-popup read at the diagnostics step both end at `dist/extension`.
- README.md / README.en.md: `python -B tools/build_extension.py` and "load the `dist/extension` folder" (every occurrence of `build_extension.py` / `` `extension` `` folder in instructions; do not rewrite historical text).

- [x] **Step 4: Run the gate**

Run: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -q && for f in tests/test_*.js; do node "$f" || exit 1; done && PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B tools/build_extension.py && test -f dist/extension/manifest.json`
Expected: 614 passed, 26 node suites pass, `Extension 1.2.0 ready`, `dist/extension/manifest.json` exists.

- [x] **Step 5: Commit**

```bash
git add -A src/extension tools tests .gitignore .github windows.ps1 FIRST_RUN_Brave.cmd README.md README.en.md
git commit -m "refactor: extension sources live in src/extension, build to dist/extension"
```

---

## Task 2: Engine modules into `src/engine/`

**Files:**
- Create: `tests/paths.py`
- Move: `server.py`, `engine_restart.py`, `engine_updates.py`, `js_runtime.py`, `platform_paths.py`, `preflight_install.py`, `native_host.py`, `windows_supervisor.py`, `windows_check.py` → `src/engine/`
- Modify: `tests/conftest.py`, `run_engine.sh`, `start_audio_engine.sh`, `windows.ps1`, `START_SaveZone.cmd`, `native_host.bat`, `hidden_launcher.vbs`, `.github/workflows/ci.yml`, `Dockerfile`, Python tests reading engine files

**Interfaces:**
- Produces `tests/paths.py` (import it as `from tests.paths import ENGINE, ROOT`, since `tests` is a package and the repo root is on pytest's path):
```python
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "src" / "extension"
ENGINE = ROOT / "src" / "engine"
LAUNCHERS = ROOT / "launchers"
LINUX = LAUNCHERS / "linux"
WINDOWS = LAUNCHERS / "windows"
DOCS = ROOT / "docs"
```
- `tests/conftest.py` inserts `str(ENGINE)` and `str(ROOT / "tools")` at `sys.path[0]` before any test import, so `import server`, `import engine_updates`, `import preflight_install` and `import build_extension` keep working from every test (including those that insert `parents[1]` themselves).

- [x] **Step 1: Write `tests/paths.py` and update the Python readers**

Add `sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "engine"))` and `.../ "tools"` at the top of `tests/conftest.py`. Update: `tests/test_install_lock_and_marker.py` and `tests/test_preflight_install.py` (`ROOT` is `Path(server.__file__).parent` → import `ENGINE`/`ROOT` from `tests.paths`; use `ENGINE` for `server.py`/`windows_supervisor.py`, `ROOT` for `PRIVACY.md`, and leave `run_engine.sh`/`START_SaveZone.cmd` at `ROOT` until Task 3); `tests/test_background_engine.py` (`native_host.py` and the inline `sys.path.insert(0, %r)` both use `ENGINE`); `tests/test_native_host_errors.py` (`HOST = ENGINE / "native_host.py"`); `tests/test_windows_runtime.py` (`windows_supervisor.py` subprocess → `ENGINE`); `tests/test_platform_host.py` (launcher paths stay `ROOT / ...` until Task 3). Find remaining path joins with `grep -rnE "(server\.py|windows_supervisor\.py|preflight_install\.py|native_host\.py|windows_check\.py|engine_restart\.py)" tests/*.py` — change only path joins (content assertions stay).

- [x] **Step 2: Run to verify failure**

Run: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest tests/test_native_host_errors.py tests/test_preflight_install.py -q`
Expected: FAIL importing `server` / missing `src/engine/native_host.py`.

- [x] **Step 3: Move the modules and fix every entry point**

`git mv` the nine files into `src/engine/`.

- `run_engine.sh` (root): after `PROJECT_DIR=...` add `ENGINE_DIR="$PROJECT_DIR/src/engine"` and `export PYTHONPATH="$ENGINE_DIR${PYTHONPATH:+:$PYTHONPATH}"`; preflight line `"$py" -B "$ENGINE_DIR/preflight_install.py"` (cwd `$PROJECT_DIR`); inline python that inserts `'$PROJECT_DIR'` into `sys.path` inserts `'$ENGINE_DIR'`; both `-m uvicorn server:app` lines gain `--app-dir "$ENGINE_DIR"`.
- `start_audio_engine.sh` (root): same two exports near the top; final `exec "$PROJECT_DIR/.venv/bin/python" -m uvicorn server:app --app-dir "$PROJECT_DIR/src/engine" …`.
- `windows.ps1`: add `$Engine = Join-Path $Project 'src\engine'`; update `$Supervisor`, `windows_check.py`, `preflight_install.py` references to `$Engine`; keep `$Extension` (dist) and `$Tools`.
- `START_SaveZone.cmd`: `"%~dp0src\engine\preflight_install.py"`; `native_host.bat`: `"%~dp0src\engine\native_host.py"`; `hidden_launcher.vbs`: `root & "\src\engine\windows_supervisor.py"`.
- `native_host.py`: `run_engine.sh` path is `HERE.parent.parent / "run_engine.sh"` for now (Task 3 changes it to `launchers/linux/`); `windows_supervisor.py` stays `HERE / ...`; `windows_supervisor.py` keeps `PROJECT_DIR = Path(__file__).resolve().parent` (it runs preflight and uvicorn from the engine dir — verify `test_windows_runtime` state assertions).
- CI `ci.yml`: `uv run python -m py_compile src/engine/server.py`. `windows-runtime.yml`: `pytest tests/test_windows_runtime.py tests/test_playlist.py` unchanged; `tools/build_extension.py` already from Task 1.
- `Dockerfile`: `CMD ["uv", "run", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "7860", "--app-dir", "src/engine"]`.

- [x] **Step 4: Run the gate**

Run: the Task 1 gate command plus `bash -n run_engine.sh start_audio_engine.sh`.
Expected: 614 passed, 26 node suites, build 1.2.0, both scripts parse.

- [x] **Step 5: Commit**

```bash
git add -A src/engine tests run_engine.sh start_audio_engine.sh windows.ps1 START_SaveZone.cmd native_host.bat hidden_launcher.vbs .github Dockerfile
git commit -m "refactor: engine python modules live in src/engine"
```

---

## Task 3: Launchers into `launchers/linux/` and `launchers/windows/`

**Files:**
- Move: `run_engine.sh`, `start_audio_engine.sh`, `native_host.sh` → `launchers/linux/`
- Move: `DIAGNOSE_Windows.cmd`, `DISABLE_AutoStart_Completely.cmd`, `DISABLE_StartAtLogin.cmd`, `ENABLE_StartAtLogin.cmd`, `FIRST_RUN_Brave.cmd`, `SAVEZONE_REPORT.cmd`, `SETUP_Windows.cmd`, `START_SaveZone.cmd`, `START_Visible_Debug.cmd`, `STOP_SaveZone.cmd`, `start_audio_engine.bat`, `native_host.bat`, `windows.ps1`, `run_engine.ps1`, `SaveZone_Report.ps1`, `hidden_launcher.vbs` → `launchers/windows/`
- Modify: `src/engine/native_host.py`, `.github/workflows/windows-runtime.yml`, Python tests that read launcher files, README.md, README.en.md

**Interfaces:**
- POSIX scripts resolve `SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"` and `PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"`; `ENGINE_DIR="$PROJECT_DIR/src/engine"`; venv/logs/lock files remain at `$PROJECT_DIR`.
- Windows scripts resolve `$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)`; `$Engine = Join-Path $Root 'src\engine'`, `$Tools = Join-Path $Root 'tools'`, `$Extension = Join-Path $Root 'dist\extension'`; `.cmd` files use `%~dp0..\..\` for root paths and `%~dp0windows.ps1` for the sibling script.
- `native_host.py` starts `HERE.parent.parent / "launchers" / "linux" / "run_engine.sh"`.

- [x] **Step 1: Update the launcher readers in tests first**

Replace root-relative launcher paths with `LINUX`/`WINDOWS` from `tests/paths.py`: `test_platform_host.py` (`SCRIPT = LINUX / "start_audio_engine.sh"`, `launcher = LINUX / "native_host.sh"`, expected manifest path `str(LINUX / "native_host.sh")`, `run_engine.sh` call `str(LINUX / "run_engine.sh")`), `test_preflight_install.py` (`run_engine.sh`, `windows_supervisor.py`, `START_SaveZone.cmd`), `test_install_lock_and_marker.py` (`run_engine.sh`), `test_alert.py` and `test_cleanup.py` (each `Path(__file__).parent.parent / "run_engine.sh"` → `LINUX / "run_engine.sh"`), `test_background_engine.py` (`windows.ps1`, `FIRST_RUN_Brave.cmd`, `native_host.bat`, `hidden_launcher.vbs`, `START_SaveZone.cmd`, `START_Visible_Debug.cmd`, `DISABLE_AutoStart_Completely.cmd`; the `ROOT.glob("*.cmd")` loop becomes `WINDOWS.glob("*.cmd")`), `test_windows_runtime.py` (`windows.ps1`). Find leftovers with `grep -rnE "(run_engine\.sh|start_audio_engine\.sh|native_host\.sh|windows\.ps1|\.cmd|\.bat|\.vbs)" tests/*.py` and change path joins only.

- [x] **Step 2: Run to verify failure**

Run: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest tests/test_platform_host.py tests/test_preflight_install.py -q`
Expected: FAIL opening `launchers/linux/...`.

- [x] **Step 3: Move and re-root**

`git mv` the files into the two launcher folders. Then:
- `launchers/linux/run_engine.sh`, `start_audio_engine.sh`: root resolution above; systemd unit `ExecStart=/bin/bash "$PROJECT_DIR/launchers/linux/run_engine.sh"`, cron line and XDG autostart use that path too; `--install-host` writes `"path": "$PROJECT_DIR/launchers/linux/native_host.sh"` and `chmod +x` that file; `--doctor` paths follow.
- `launchers/linux/native_host.sh`: `DIR` is now `launchers/linux`, so the project venv is `$DIR/../../.venv/bin/python` and the host script is `$DIR/../../src/engine/native_host.py`.
- `src/engine/native_host.py`: run_engine path becomes `HERE.parent.parent / "launchers" / "linux" / "run_engine.sh"`.
- `launchers/windows/windows.ps1`: `$Root`/`$Engine`/`$Tools`/`$Extension`; requirements, build script, extension manifest, extension load path, supervisor, windows_check, shortcut WorkingDirectory and any `$Project` joins updated; `Register-NativeHost` path is `Join-Path $PSScriptRoot 'native_host.bat'`.
- `.cmd`/`.bat`/`.vbs` in `launchers/windows/`: swap `%~dp0` to `%~dp0..\..\` for root paths (`.venv`, `engine.log`, `src\engine\...`, `tools\build_extension.py`, `dist\extension`) while sibling calls (`%~dp0windows.ps1`, `%~dp0SaveZone_Report.ps1`, `%~dp0native_host.bat`) stay; `native_host.bat` calls `"%~dp0..\..\src\engine\native_host.py"`; `hidden_launcher.vbs` uses `root & "\src\engine\windows_supervisor.py"` with `root` two levels up.
- `.github/workflows/windows-runtime.yml`: PowerShell parse step globs `launchers\windows\*.ps1`.
- README.md / README.en.md: every command path (`./run_engine.sh` → `./launchers/linux/run_engine.sh`, `./start_audio_engine.sh …`, `START_SaveZone.cmd`, `SETUP_Windows.cmd`, `FIRST_RUN_Brave.cmd`, `STOP_SaveZone.cmd`, `DIAGNOSE_Windows.cmd`, `ENABLE_StartAtLogin.cmd`, `DISABLE_…`, `SAVEZONE_REPORT.cmd`, `start_audio_engine.bat`, `run_engine.ps1`) gains its folder prefix.

- [x] **Step 4: Run the gate**

Run: the Task 1 gate command plus `bash -n launchers/linux/*.sh`.
Expected: 614 passed, 26 node suites, build 1.2.0, all three scripts parse. CI's windows job will parse the ps1 files on push; locally check with `grep -n "PSScriptRoot\|%~dp0" launchers/windows/* your changed paths`.

- [x] **Step 5: Commit**

```bash
git add -A launchers src/engine/native_host.py tests .github README.md README.en.md
git commit -m "refactor: launchers live under launchers/linux and launchers/windows"
```

---

## Task 4: Secondary docs and screenshots into `docs/`

**Files:**
- Move: `WINDOWS_CHANGES.md`, `README_WINDOWS_AR.txt`, `START_HERE_AR.html`, `screenshots/` → `docs/`
- Modify: `README.md`, `README.en.md`, links inside moved docs

**Interfaces:** none (documentation only). Root keeps `README.md`, `README.en.md`, `PRIVACY.md`, `LICENSE`, `NOTICE.txt`.

- [x] **Step 1: Find every link to the moved docs**

Run: `grep -rn "START_HERE_AR\|WINDOWS_CHANGES\|README_WINDOWS\|screenshots/" --include=*.md --include=*.html --include=*.txt --include=*.py --include=*.js . | grep -v "\.venv\|\.zcode\|docs/superpowers"`
Record every hit; tests must not read these by root path (if any does, update it to `DOCS`).

- [x] **Step 2: Move and relink**

`git mv` the four paths into `docs/`. Update root README links: `docs/START_HERE_AR.html`, `docs/WINDOWS_CHANGES.md`, `docs/screenshots/audio-mode.png`, `docs/screenshots/download-formats.png`; inside `docs/START_HERE_AR.html`, `docs/README_WINDOWS_AR.txt` and `docs/WINDOWS_CHANGES.md` fix relative links to sibling docs/screenshots/launchers.

- [x] **Step 3: Run the gate**

Run: the Task 1 gate command and `grep -rln "](screenshots/\|](START_HERE_AR\|](WINDOWS_CHANGES\|](README_WINDOWS" README.md README.en.md docs/`.
Expected: gate green; grep prints nothing (no un-prefixed links).

- [x] **Step 4: Commit**

```bash
git add -A docs README.md README.en.md
git commit -m "docs: move Windows guides and screenshots under docs/"
```

---

## Task 5: e2e drivers into `tests/e2e/` and layout test

**Files:**
- Move: `tests/e2e_dbg_after_nav.js`, `tests/e2e_dbg_refresh.js`, `tests/e2e_drive.js`, `tests/e2e_fake_youtube.py`, `tests/e2e_probe.js`, `tests/e2e_sequence.js`, `tests/e2e_stub_engine.py` → `tests/e2e/`
- Create: `tests/test_repo_layout.py`
- Modify: any README/e2e command that names `tests/e2e_sequence.js`

**Interfaces:**
- `tests/test_repo_layout.py` reads `tests/paths.py` and asserts the root directory holds only the allowed files (`README.md`, `README.en.md`, `PRIVACY.md`, `LICENSE`, `NOTICE.txt`, `AGENTS.md`, `.gitignore`, `.dockerignore`, `Dockerfile`, `pyproject.toml`, `uv.lock`, `pytest.ini`, `requirements-windows.txt`) and that `src/extension/manifest.json`, `src/engine/server.py`, `launchers/linux/run_engine.sh`, `launchers/windows/windows.ps1`, `tools/build_extension.py`, `docs/START_HERE_AR.html` exist.

- [x] **Step 1: Write the failing layout test**

```python
from tests.paths import ROOT, EXTENSION, ENGINE, LINUX, WINDOWS, DOCS

ALLOWED_ROOT = {
    "README.md", "README.en.md", "PRIVACY.md", "LICENSE", "NOTICE.txt", "AGENTS.md",
    ".gitignore", ".dockerignore", "Dockerfile", "pyproject.toml", "uv.lock",
    "pytest.ini", "requirements-windows.txt",
}
RUNTIME_ARTIFACTS = {
    "engine.log", "engine.pid", "engine.lock", "engine.alert", "restart.log",
    "SaveZone-report.txt",
}

def test_root_keeps_only_project_metadata():
    top = {p.name for p in ROOT.iterdir()
           if p.is_file() and not p.name.startswith(".") and p.name not in RUNTIME_ARTIFACTS}
    assert top <= ALLOWED_ROOT, sorted(top - ALLOWED_ROOT)

def test_source_folders_exist():
    for path in [EXTENSION / "manifest.json", ENGINE / "server.py",
                 LINUX / "run_engine.sh", WINDOWS / "windows.ps1",
                 ROOT / "tools" / "build_extension.py", DOCS / "START_HERE_AR.html"]:
        assert path.is_file(), path
```

(`tests` itself and `.github`/`src`/`launchers`/`tools`/`docs`/`dist` are directories, not files; hidden files are skipped because `.zcode` is untracked; runtime logs are ignored because the engine writes them to the repo root during local runs.)

- [x] **Step 2: Run to verify failure**

Run: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest tests/test_repo_layout.py -q`
Expected: FAIL until the e2e moves and root leftovers from earlier tasks are gone.

- [x] **Step 3: Move the e2e drivers and fix their internal path assumptions**

`git mv tests/e2e_* tests/e2e/`; inside `tests/e2e/e2e_sequence.js` the unpacked path stays `dist/extension`, and helper paths to sibling files resolve inside `tests/e2e/`. Update any README command that names `tests/e2e_sequence.js`. Remove any leftover root file that is in the target folders (check `git ls-files` root list against `ALLOWED_ROOT`).

- [x] **Step 4: Run the full gate and the e2e syntax checks**

Run: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -q && for f in tests/test_*.js; do node "$f" || exit 1; done && for f in tests/e2e/e2e_*.js; do node --check "$f" || exit 1; done && PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B tools/build_extension.py && git status --short`
Expected: **614 passed** (plus the 2 new layout tests → 616), 26 node suites pass, all e2e JS parse, `Extension 1.2.0 ready`, `git status` clean apart from untracked `.zcode/` and `docs/superpowers/`.

- [x] **Step 5: Commit**

```bash
git add -A tests README.md README.en.md
git commit -m "test: move e2e drivers under tests/e2e and pin the repo layout"
```

---

## Out of scope

- Splitting `content.js` (#13) — that is a code refactor with its own plan, not a move.
- Renaming `tests/test_*.py|js` into unit/integration subfolders — flat test names are already consistent and renaming 82 files adds churn with no functional gain.
- Changing log, state, venv or download locations (Linux logs stay at the repo root, Windows runtime in `%LOCALAPPDATA%\SaveZone`).
- Making `pyproject.toml` a package build (`hatchling` packaging stays off) — the engine runs from source and from `uv sync`.

## Execution handoff

Suggested order is strict (1 → 5); each task ends with the whole gate green and one commit on a feature branch (e.g. `refactor/repo-layout`) merged into `main` with `--no-ff` after Task 5, or one PR for the branch. Windows CI (`windows-runtime`) should be watched after Task 3 because the PowerShell parse glob and launcher paths change there; no real Windows machine is available here.
