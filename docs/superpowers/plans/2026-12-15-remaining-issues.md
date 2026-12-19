# Remaining Issues After PR #32 — Implementation Plan

**Goal:** Close the remaining open issues after the #32 merge with small, independently shippable changes.

**Architecture:** Six tracks, each its own PR: A engine hardening (#33), B format cache (#22), C extension update notice (#5), D keyboard shortcuts (#12), E playback-speed buttons (#23), F per-site auto-detect (#21). Tracks do not share files except `manifest.json` and `background.js`, so they can land in any order; A goes first.

**Tech Stack:** Chrome MV3 (vanilla JS, service-worker `background.js`), FastAPI engine (`server.py`), Python 3.14 + pytest, node test scripts under `tests/`.

**Spec:** issues https://github.com/AbdelrhmanUZaki/SaveZone/issues/33, /22, /5, /12, /23, /21. Not included, with the reason in "Out of scope" below: /24, /13.

## Global Constraints

- Every Python run uses `PYTHONDONTWRITEBYTECODE=1` and `-B`; no `__pycache__` in the repo.
- MIT licence stays; no proprietary text; `extension/` is never committed.
- No `<all_urls>` in `host_permissions`. Site-wide access is `optional_host_permissions` plus an explicit `chrome.permissions.request` from a user gesture.
- No new host permission except `https://api.github.com/*` in Track C.
- Track C bumps `manifest.json` to `1.2.0` and removes the "stays 1.1.0" note. Every other track leaves the version alone.
- Commit format: subject plus Why / What / Tests body, one concern per commit.
- Before each PR: `pytest -q` (600+ tests), every `tests/test_*.js` with `node`, `python -B build_extension.py`.

## Review Focus

These are the failure modes the issues imply but no existing test covers. Each is pinned to a task test:

1. A refusal switch that still makes the request it refuses (A1).
2. A launcher starting the engine while another install is swapping files (A4, A5).
3. Auto-detect running on a site the user never enabled, or after permission revoke (F1, F3).
4. The update check contacting GitHub when it should not, or on every popup open (C1).
5. The speed buttons drifting from the native YouTube player's speed (E1).

---

## Track A — Engine follow-ups (#33)

### Task A1: Gate remote challenge scripts on the refusal switch

**Files:**
- Modify: `server.py` (`get_ydl_common_opts`)
- Modify: `PRIVACY.md`, `README.md`, `README.en.md` (one sentence)
- Test: `tests/test_challenge_scripts_switch.py`

**Interfaces:**
- Consumes: `engine_updates.challenge_scripts_enabled() -> bool`, `js_runtime.remote_components_opts() -> list`, `js_runtime.js_runtimes_opts() -> dict`
- Produces: none

- [x] **Step 1: Write the failing tests**

```python
import server

def test_refused_scripts_do_not_set_remote_components(monkeypatch):
    monkeypatch.setattr(server.js_runtime, "js_runtimes_opts", lambda: {})
    monkeypatch.setattr(server.js_runtime, "remote_components_opts", lambda: ["ejs:github"])
    monkeypatch.setattr(server.engine_updates, "challenge_scripts_enabled", lambda: False)
    assert "remote_components" not in server.get_ydl_common_opts()

def test_allowed_scripts_keep_remote_components(monkeypatch):
    monkeypatch.setattr(server.js_runtime, "js_runtimes_opts", lambda: {})
    monkeypatch.setattr(server.js_runtime, "remote_components_opts", lambda: ["ejs:github"])
    monkeypatch.setattr(server.engine_updates, "challenge_scripts_enabled", lambda: True)
    assert server.get_ydl_common_opts()["remote_components"] == ["ejs:github"]
```

- [x] **Step 2: Run to verify failure**

Run: `pytest tests/test_challenge_scripts_switch.py -v`
Expected: the refused test FAILS because `remote_components` is present.

- [x] **Step 3: Implement the gate in `server.py`**

Wrap the existing block:

```python
if engine_updates.challenge_scripts_enabled():
    remote = js_runtime.remote_components_opts()
    if remote:
        opts["remote_components"] = remote
```

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_challenge_scripts_switch.py -v`
Expected: 2 passed.

- [x] **Step 5: Document the allowed path**

Add one sentence to all three docs, next to the `yt-dlp-ejs` bullet: when the scripts are allowed but not installed locally (uv venv, failed pip), yt-dlp may fetch them from GitHub.

- [x] **Step 6: Commit**

```bash
git add server.py PRIVACY.md README.md README.en.md tests/test_challenge_scripts_switch.py
git commit -m "fix(engine): the challenge-scripts refusal also stops the GitHub fetch"
```

### Task A2: Age the install marker while waiting

**Files:**
- Modify: `server.py` (`watch_preflight_install`)
- Test: `tests/test_install_lock_and_marker.py`

**Interfaces:**
- Consumes: `engine_updates.INSTALL_LOCK_STALE_SECONDS`
- Produces: `preflight_marker_is_stale(marker: pathlib.Path) -> bool`

- [x] **Step 1: Write the failing tests**

Add to `tests/test_install_lock_and_marker.py`:

```python
def test_stale_marker_is_ignored_and_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: tmp_path)
    marker = tmp_path / "installing"
    marker.write_text("2026.12.6\n1", encoding="utf-8")   # 1970: stale
    assert server.watch_preflight_install() is False
    assert not marker.exists()

def test_watcher_clears_a_marker_that_dies_while_waiting(tmp_path, monkeypatch):
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: tmp_path)
    marker = tmp_path / "installing"
    marker.write_text(f"2026.12.6\n{time.time()}", encoding="utf-8")
    assert server.watch_preflight_install() is True
    marker.write_text("2026.12.6\n1", encoding="utf-8")   # the install dies now
    deadline = time.time() + 3
    while server.install_in_progress() and time.time() < deadline:
        time.sleep(0.05)
    assert server.install_in_progress() is False
    assert not marker.exists()
```

- [x] **Step 2: Run to verify failure**

Run: `pytest tests/test_install_lock_and_marker.py -k marker -v`
Expected: the second test FAILS (stays installing).

- [x] **Step 3: Implement the age check**

Extract the existing timestamp parsing into `preflight_marker_is_stale(marker: Path) -> bool` (unreadable, missing stamp, or older than `INSTALL_LOCK_STALE_SECONDS`). Call it at startup as today, and inside `wait_for_it()` before each `sleep(1)`; when stale, unlink the marker and break.

- [x] **Step 4: Run the tests**

Run: `pytest tests/test_install_lock_and_marker.py -v`
Expected: all pass.

- [x] **Step 5: Commit**

```bash
git add server.py tests/test_install_lock_and_marker.py
git commit -m "fix(engine): a killed pre-flight cannot leave the install gate closed for ever"
```

### Task A3: Keep a failed release's state until a newer release appears

**Files:**
- Modify: `engine_updates.py` (`check_and_update`)
- Test: `tests/test_engine_updates.py`

**Interfaces:**
- Consumes: `read_state() -> dict`, `write_state(dict) -> None`
- Produces: none

- [x] **Step 1: Write the failing test**

```python
def test_a_failed_version_keeps_its_state_when_the_check_runs_again(settings, monkeypatch):
    engine_updates.write_state({
        "pending_install": "2026.12.12",
        "last_result": "install_failed",
        "last_error": {"message": "pip said no"},
        "last_install_attempt": time.time(),
    })
    monkeypatch.setattr(engine_updates, "installed_version", lambda: "2026.12.6")
    monkeypatch.setattr(engine_updates, "latest_version", lambda: "2026.12.12")
    result = engine_updates.check_and_update(force=True)
    state = engine_updates.read_state()
    assert result["status"] == "available"
    assert result["ask_restart"] is False
    assert state["last_result"] == "install_failed"
    assert state["last_error"]["message"] == "pip said no"
```

- [x] **Step 2: Run to verify failure**

Run: `pytest tests/test_engine_updates.py -k failed_version -v`
Expected: FAIL (state says `available`).

- [x] **Step 3: Implement**

In `check_and_update()`, before the `state.update(...)` that sets `available`, branch:

```python
same_failed = (state.get("last_result") == "install_failed"
               and state.get("pending_install") == latest)
if same_failed:
    state["last_check"] = now
    state["latest"] = latest
    write_state(state)
    return {"status": "available", "current": current, "to": latest, "ask_restart": False}
```

A different `latest` still resets the state.

- [x] **Step 4: Run the test**

Run: `pytest tests/test_engine_updates.py -v`
Expected: all pass.

- [x] **Step 5: Commit**

```bash
git add engine_updates.py tests/test_engine_updates.py
git commit -m "fix(updater): a failed release keeps its failure state across checks"
```

### Task A4: Wait for a live install lock and release only your own lock

**Files:**
- Modify: `engine_updates.py` (`install_lock`, remove `INSTALL_LOCK_TIMEOUT`)
- Modify: `tests/test_preflight_install.py` (the old `test_two_installs_do_not_fight`)
- Test: `tests/test_install_lock_and_marker.py`

**Interfaces:**
- Consumes: `lock_is_stale(path) -> bool`
- Produces: none

- [x] **Step 1: Write the failing tests**

```python
def test_a_live_lock_is_waited_for_not_timed_out(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    started = threading.Event(); released = threading.Event(); order = []

    def first():
        with engine_updates.install_lock() as mine:
            assert mine
            started.set()
            assert released.wait(5)
            order.append("first-out")

    def second():
        assert started.wait(5)
        with engine_updates.install_lock() as mine:
            assert mine
            order.append("second-in")

    t1 = threading.Thread(target=first); t2 = threading.Thread(target=second)
    t1.start(); t2.start()
    time.sleep(0.6)
    assert order == []            # second is still waiting
    released.set(); t1.join(5); t2.join(5)
    assert order == ["first-out", "second-in"]

def test_release_does_not_delete_someone_elses_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    with engine_updates.install_lock():
        (tmp_path / "install.lock").write_text(f"999999\n{time.time()}", encoding="utf-8")
    assert (tmp_path / "install.lock").exists()
```

Replace `test_two_installs_do_not_fight` in `tests/test_preflight_install.py`: a live lock no longer makes `apply_pending_install()` return `busy`; it makes it wait. The test starts a thread that holds the lock for 0.5 s, calls `apply_pending_install()` on the main thread, and asserts it finished only after the release and did not install anything while the lock was held.

- [x] **Step 2: Run to verify failure**

Run: `pytest tests/test_install_lock_and_marker.py -k lock -v`
Expected: both fail (unconditional unlink; the old 120 s timeout is the behavior being replaced).

- [x] **Step 3: Implement**

- Remove the 120 s deadline: on `FileExistsError`, if `lock_is_stale(path)` remove and continue; otherwise `sleep(0.5)` and retry. The 30-minute stale rule is the only bound.
- In `finally`, read the file, parse `pid\ntime`; unlink only when the pid is `os.getpid()`. Leave another process's lock alone.
- Delete the now-unused `INSTALL_LOCK_TIMEOUT` and update the comment.

- [x] **Step 4: Run the tests**

Run: `pytest tests/test_install_lock_and_marker.py -v`
Expected: all pass.

- [x] **Step 5: Commit**

```bash
git add engine_updates.py tests/test_install_lock_and_marker.py tests/test_preflight_install.py
git commit -m "fix(updater): wait for a live installer and unlink only our own lock"
```

### Task A5: Take the lock before writing the install marker

**Files:**
- Modify: `preflight_install.py`
- Modify: `server.py` (marker reader tolerates a third line)
- Test: `tests/test_preflight_install.py`

**Interfaces:**
- Consumes: `engine_updates.install_lock()`, `engine_updates.apply_pending_install()`
- Produces: marker format `target\nepoch\npid`

- [x] **Step 1: Write the failing test**

```python
def test_preflight_holds_the_lock_while_the_marker_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_updates, "settings_dir", lambda: tmp_path)
    seen = {}
    @contextlib.contextmanager
    def fake_lock():
        (tmp_path / "install.lock").write_text(f"{os.getpid()}\n{time.time()}", encoding="utf-8")
        seen["locked"] = True
        try:
            yield True
        finally:
            (tmp_path / "install.lock").unlink(missing_ok=True)
    monkeypatch.setattr(engine_updates, "install_lock", fake_lock)
    def fake_apply():
        marker = tmp_path / "installing"
        seen["marker"] = marker.exists()
        seen["owner"] = marker.read_text().splitlines()[2]
        return {"status": "nothing"}
    monkeypatch.setattr(engine_updates, "apply_pending_install", fake_apply)
    monkeypatch.setattr(engine_updates, "pending_install_version", lambda: "2026.12.12")
    assert preflight_install.install_pending() == 0
    assert seen["locked"] is True
    assert seen["marker"] is True
    assert seen["owner"] == str(os.getpid())
    assert not (tmp_path / "installing").exists()
    assert not (tmp_path / "install.lock").exists()
```

- [x] **Step 2: Run to verify failure**

Run: `pytest tests/test_preflight_install.py -k holds_the_lock -v`
Expected: FAIL (marker is written before the lock, no pid line).

- [x] **Step 3: Implement**

In `install_pending()`, wrap marker + install in `with engine_updates.install_lock() as mine:`; if `not mine`, print and return 0. Write `f"{target}\n{time.time()}\n{os.getpid()}"`; in `finally`, unlink only when the file's third line is our pid. `apply_pending_install()` re-enters the same-thread lock (thread-local depth), so it still works.

- [x] **Step 4: Run the tests**

Run: `pytest tests/test_preflight_install.py -v`
Expected: all pass.

- [x] **Step 5: Commit**

```bash
git add preflight_install.py server.py tests/test_preflight_install.py
git commit -m "fix(updater): the pre-flight owns its marker and never starts an engine mid-install"
```

---

## Track B — Reuse the playback extraction for downloads (#22)

### Task B1: Cache the deduped format list from a stream extraction

**Files:**
- Modify: `server.py` (`get_stream`, `get_formats`, module state)
- Test: `tests/test_formats_cache.py`

**Interfaces:**
- Produces: `remember_formats(video_id: str, data: dict) -> None` and `cached_formats(video_id: str) -> dict | None`

- [x] **Step 1: Write the failing test**

```python
import pytest
from fastapi.testclient import TestClient
import server

VIDEO = "dQw4w9WgXcQ"
H = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}
INFO = {"title": "t", "formats": [
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a",
     "height": 360, "url": "https://cdn/18", "protocol": "https"},
]}

@pytest.fixture
def client():
    return TestClient(server.app)

def test_formats_reuses_the_stream_extraction(client, monkeypatch):
    calls = {"formats": 0, "stream": 0}
    def fake_stream(video_id):
        calls["stream"] += 1
        return INFO
    def fake_formats(video_id):
        calls["formats"] += 1
        return INFO, "android"
    monkeypatch.setattr(server, "_extract_info_for_stream", fake_stream)
    monkeypatch.setattr(server, "extract_youtube_info", fake_formats)
    assert client.get(f"/stream/{VIDEO}", headers=H).status_code == 200
    assert client.get(f"/formats/{VIDEO}", headers=H).status_code == 200
    assert calls == {"stream": 1, "formats": 0}
```

- [x] **Step 2: Run to verify failure**

Run: `pytest tests/test_formats_cache.py -v`
Expected: FAIL with `formats == 1`.

- [x] **Step 3: Implement**

Add `_formats_cache: dict[str, dict]`, `_formats_cache_lock`, `FORMATS_CACHE_TTL_SECONDS = 3600`, `FORMATS_CACHE_MAX_ENTRIES = 32`. `remember_formats` stores `{"data": data, "ts": time.time()}` and prunes oldest. `cached_formats` returns the data while fresh.

In `get_stream`, after `info = _extract_info_for_stream(video_id)`: `remember_formats(video_id, collect_and_dedupe_formats(info))`.
In `get_formats`, before `extract_youtube_info`: return `cached_formats(video_id)` when present; otherwise extract and remember.

- [x] **Step 4: Run the tests**

Run: `pytest tests/test_formats_cache.py -v && pytest -q`
Expected: all pass.

- [x] **Step 5: Commit**

```bash
git add server.py tests/test_formats_cache.py
git commit -m "perf(engine): /formats reuses the extraction /stream already did"
```

---

## Track C — Extension update notice (#5)

### Task C1: Daily GitHub release check in the background

**Files:**
- Create: `update_check.js`
- Modify: `background.js` (import and message handler)
- Modify: `manifest.json` (`host_permissions` += `https://api.github.com/*`)
- Test: `tests/test_update_check.js`

**Interfaces:**
- Produces on `globalThis`: `checkExtensionUpdate({fetchImpl, currentVersion, now}) -> Promise<{updateAvailable, latest, url, checkedAt}>`
- Storage key: `sz_update_notice`

- [x] **Step 1: Write the failing test**

```javascript
const sandbox = {};
vm.runInNewContext(read('update_check.js'), sandbox);
const notice = await sandbox.checkExtensionUpdate({
  fetchImpl: async () => ({ok: true, json: async () => ({tag_name: 'v1.2.0', html_url: 'https://example/rel'})}),
  currentVersion: '1.1.0',
  now: 0,
});
assert.equal(notice.updateAvailable, true);
assert.equal(notice.latest, '1.2.0');
```

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_update_check.js`
Expected: FAIL, `checkExtensionUpdate` is not a function.

- [x] **Step 3: Implement**

`update_check.js` is a classic script; it sets `globalThis.checkExtensionUpdate`. It fetches `https://api.github.com/repos/AbdelrhmanUZaki/SaveZone/releases/latest` with `Accept: application/vnd.github+json`, strips a leading `v`, compares dotted numbers to `currentVersion`. `background.js` (a module) does `import './update_check.js';` and calls it at service-worker start when the stored `checkedAt` is older than 24 h; also answer a `GET_UPDATE_NOTICE` message. Store the result in `chrome.storage.local`. Add the host permission.

- [x] **Step 4: Run the tests**

Run: `node tests/test_update_check.js`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add update_check.js background.js manifest.json tests/test_update_check.js
git commit -m "feat(extension): check the latest GitHub release once a day"
```

### Task C2: Show the notice in the popup, and bump the version

**Files:**
- Modify: `popup.js`, `popup.html`, `i18n.js`
- Modify: `manifest.json` (`version` 1.2.0)
- Modify: `README.md`, `README.en.md` (remove "stays 1.1.0"; add the update steps)
- Modify: `PRIVACY.md` (GitHub API row)
- Test: `tests/test_update_check.js`

**Interfaces:**
- Consumes: `sz_update_notice` from Task C1
- Produces on `globalThis` in `update_check.js`: `formatUpdateNotice(notice) -> {summary: string, steps: string[]}`

- [x] **Step 1: Write the failing test**

Add to `tests/test_update_check.js` (same vm sandbox):

```javascript
const copy = sandbox.formatUpdateNotice({updateAvailable: true, latest: '1.2.0'});
assert.match(copy.summary, /1\.2\.0/);
assert.equal(copy.steps.length, 3);
assert.match(copy.steps[0], /git pull/);
```

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_update_check.js`
Expected: FAIL, `formatUpdateNotice` is not a function.

- [x] **Step 3: Implement**

Add `formatUpdateNotice` to `update_check.js` returning the summary and the three steps from the issue. In the popup footer, call it when `sz_update_notice.updateAvailable` is true, render the summary and steps, and open the release URL on click. Add the three i18n strings in English and Egyptian Arabic. Bump the manifest version and update the two READMEs.

- [x] **Step 4: Run the tests and the build**

Run: `node tests/test_update_check.js && python -B build_extension.py`
Expected: PASS, `Extension 1.2.0 ready`.

- [x] **Step 5: Commit**

```bash
git add popup.js popup.html i18n.js manifest.json README.md README.en.md PRIVACY.md tests/test_update_check.js
git commit -m "feat(popup): show an update notice with the three install paths"
```

---

## Track D — Keyboard shortcuts (#12)

### Task D1: Add two configurable commands

**Files:**
- Modify: `manifest.json` (`commands`)
- Modify: `background.js` (`chrome.commands.onCommand`)
- Modify: `content.js` (message branch)
- Modify: `README.md`, `README.en.md` (shortcut table)
- Test: `tests/test_shortcuts.js`

**Interfaces:**
- Message: `{type: "SHORTCUT", command: "toggle-playback" | "toggle-savezone"}`

- [x] **Step 1: Write the failing test**

```javascript
let onCommand;
const sent = [];
const chrome = {
  commands: {onCommand: {addListener: (fn) => { onCommand = fn; }}},
  tabs: {
    query: async () => [{id: 7}],
    sendMessage: async (tabId, message) => { sent.push({tabId, message}); },
  },
};
// vm.runInNewContext(backgroundSrc, sandbox) with this chrome in the sandbox.
await onCommand('toggle-playback');
assert.deepEqual(sent, [{tabId: 7, message: {type: 'SHORTCUT', command: 'toggle-playback'}}]);
```

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_shortcuts.js`
Expected: FAIL, no listener.

- [x] **Step 3: Implement**

Manifest:

```json
"commands": {
  "toggle-playback": {"suggested_key": {"default": "Alt+Shift+P"}, "description": "Play or pause SaveZone audio"},
  "toggle-savezone": {"suggested_key": {"default": "Alt+Shift+M"}, "description": "Turn SaveZone on or off for this tab"}
}
```

Background: query the active tab, send the `SHORTCUT` message. Content: `toggle-playback` clicks the existing `#yt-play` button; `toggle-savezone` calls the same function the overlay toggle uses.

- [x] **Step 4: Run the tests**

Run: `node tests/test_shortcuts.js`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add manifest.json background.js content.js README.md README.en.md tests/test_shortcuts.js
git commit -m "feat(extension): Alt+Shift+P and Alt+Shift+M shortcuts"
```

---

## Track E — Playback-speed buttons (#23)

### Task E1: Add −, reset and + around the speed display

**Files:**
- Create: `playback_speed.js` (loaded before `content.js`)
- Modify: `manifest.json` (content script list)
- Modify: `content.js` (player markup, buttons, CSS)
- Test: `tests/test_playback_speed.js`

**Interfaces:**
- Produces on `globalThis`: `SaveZoneSpeed.next(current: number, delta: 1 | -1) -> number`, `SaveZoneSpeed.reset() -> 1`

- [x] **Step 1: Write the failing test**

```javascript
vm.runInNewContext(read('playback_speed.js'), sandbox);
assert.equal(sandbox.SaveZoneSpeed.next(1, 1), 1.25);
assert.equal(sandbox.SaveZoneSpeed.next(2, 1), 2);
assert.equal(sandbox.SaveZoneSpeed.next(0.5, -1), 0.5);
```

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_playback_speed.js`
Expected: FAIL, file missing.

- [x] **Step 3: Implement**

`playback_speed.js` holds the seven options and the clamp. In the mini player replace the `.ytap-speed` select block with:

```html
<div class="ytap-speed">
  <button id="yt-speed-down" aria-label="Slower">−</button>
  <button id="yt-speed-reset" aria-label="Reset speed">1x</button>
  <button id="yt-speed-up" aria-label="Faster">+</button>
</div>
```

Wire the buttons to `applyPlaybackSpeed(SaveZoneSpeed.next(playbackSpeed, ±1))` and reset to 1. `syncPlaybackSpeedControls()` updates the reset button's text to the current speed. Remove the old `#yt-speed` change listener.

- [x] **Step 4: Run the tests and the e2e**

Run: `node tests/test_playback_speed.js` and extend `tests/e2e_sequence.js` with three clicks, asserting `playbackRate` 1.25 → 1.5 → 1.
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add playback_speed.js manifest.json content.js tests/test_playback_speed.js tests/e2e_sequence.js
git commit -m "feat(player): minus, reset and plus speed buttons"
```

---

## Track F — Auto-detect on sites the user enables (#21)

### Task F1: Register and unregister detect scripts per origin

**Files:**
- Modify: `background.js`
- Test: `tests/test_autodetect_background.js`

**Interfaces:**
- Messages: `ENABLE_AUTODETECT {origin}`, `DISABLE_AUTODETECT {origin}`, `GET_AUTODETECT -> {origins: string[]}`
- Script id: `savezone-detect:<origin>`
- Storage key: `sz_autodetect_origins`

- [x] **Step 1: Write the failing test**

```javascript
let onMessage;
const registered = [];
const chrome = {
  runtime: {onMessage: {addListener: (fn) => { onMessage = fn; }}, sendMessage: async () => {}},
  scripting: {
    registerContentScripts: async (scripts) => { registered.push(...scripts); },
    unregisterContentScripts: async () => {},
    getRegisteredContentScripts: async () => registered,
  },
  storage: {local: {get: async () => ({}), set: async () => {}}},
};
// vm.runInNewContext(backgroundSrc, sandbox) with this chrome in the sandbox.
await new Promise((resolve) => onMessage(
  {type: 'ENABLE_AUTODETECT', origin: 'https://example.com'}, {}, resolve));
assert.equal(registered[0].id, 'savezone-detect:https://example.com');
assert.deepEqual(registered[0].matches, ['https://example.com/*']);
```

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_autodetect_background.js`
Expected: FAIL, no handler.

- [x] **Step 3: Implement**

In `background.js`: `chrome.scripting.registerContentScripts([{id, matches: [origin + '/*'], js: ['detect.js'], runAt: 'document_idle'}])`, store the origin list, and at service-worker start re-register stored origins that are missing (`chrome.scripting.getRegisteredContentScripts`). `DISABLE_AUTODETECT` calls `unregisterContentScripts({ids:[id]})` and removes the origin.

- [x] **Step 4: Run the test**

Run: `node tests/test_autodetect_background.js`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add background.js tests/test_autodetect_background.js
git commit -m "feat(extension): register the page detector per enabled origin"
```

### Task F2: Detect media on the page and offer a download

**Files:**
- Create: `detect.js`
- Test: `tests/test_detect.js`

**Interfaces:**
- Produces on `globalThis`: `SaveZoneDetect.findMediaCandidates(documentLike) -> string[]`
- Message: `{type: "DOWNLOAD_LINK", url: location.href}`

- [x] **Step 1: Write the failing test**

```javascript
const doc = {
  querySelector: (s) => s.includes('og:video') ? {content: 'https://cdn/x.mp4'} : null,
  querySelectorAll: () => [],
};
assert.deepEqual(sandbox.SaveZoneDetect.findMediaCandidates(doc), ['https://cdn/x.mp4']);
```

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_detect.js`
Expected: FAIL, file missing.

- [x] **Step 3: Implement**

`findMediaCandidates` checks `video[src]`, `video source[src]`, `meta[property="og:video"]`, `meta[name="twitter:player:stream"]`, and anchors whose path ends in `.mp4|.webm|.m4a|.mp3`. When the list is non-empty, add a fixed bottom-right button `#savezone-detect-btn` ("Download with SaveZone"); on click send `DOWNLOAD_LINK` with `location.href` and show a small toast from the response (`Download started` / the error). Remove the button when the list is empty.

- [x] **Step 4: Run the test**

Run: `node tests/test_detect.js`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add detect.js tests/test_detect.js
git commit -m "feat(extension): offer a download when a page has media"
```

### Task F3: A per-site toggle in the popup

**Files:**
- Create: `autodetect.js` (popup side, loaded before `popup.js`)
- Modify: `popup.html` (script tag + checkbox), `popup.js` (wire), `i18n.js`
- Test: `tests/test_autodetect_popup.js`

**Interfaces:**
- Consumes: F1 messages and `chrome.permissions.request`
- Produces on `globalThis`: `SaveZoneAutoDetect.toggle(origin, wanted, chromeApi) -> Promise<{ok: boolean, reason?: string}>`

- [x] **Step 1: Write the failing test**

```javascript
const calls = [];
const chromeApi = {
  permissions: {request: async (p) => { calls.push(['request', p]); return true; }},
  runtime: {sendMessage: async (m) => { calls.push(['send', m]); return {origins: ['https://example.com']}; }},
};
const res = await sandbox.SaveZoneAutoDetect.toggle('https://example.com', true, chromeApi);
assert.equal(res.ok, true);
assert.deepEqual(calls[0], ['request', {origins: ['https://example.com/*']}]);
assert.deepEqual(calls[1], ['send', {type: 'ENABLE_AUTODETECT', origin: 'https://example.com'}]);
```

Add a second assertion: when `permissions.request` resolves `false`, `res.ok` is false and no message is sent.

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_autodetect_popup.js`
Expected: FAIL, file missing.

- [x] **Step 3: Implement**

`autodetect.js` sets `globalThis.SaveZoneAutoDetect.toggle`. It requests `{origins: [origin + '/*']}` for enabling; on refusal returns `{ok:false, reason:'denied'}`; on grant sends `ENABLE_AUTODETECT`. Disabling sends `DISABLE_AUTODETECT` without a permission request.

Add a "Detect downloads on this site" checkbox in the popup settings. On change, derive the origin from the active tab (`http:`/`https:` only) and call `toggle`; if it fails, restore the checkbox. On open, ask `GET_AUTODETECT` and tick the box when the origin is listed.

- [x] **Step 4: Run the test**

Run: `node tests/test_autodetect_popup.js`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add autodetect.js popup.html popup.js i18n.js tests/test_autodetect_popup.js
git commit -m "feat(popup): per-site auto-detect toggle"
```

### Task F4: Document the feature and its privacy cost

**Files:**
- Modify: `README.md`, `README.en.md`, `PRIVACY.md`
- Test: `tests/test_docs_autodetect.js`

- [x] **Step 1: Write the failing docs test**

Assert both READMEs contain "auto-detect" and `PRIVACY.md` contains the sentence about reading media URLs on enabled sites only.

- [x] **Step 2: Run to verify failure**

Run: `node tests/test_docs_autodetect.js`
Expected: FAIL.

- [x] **Step 3: Write the docs**

README: how to enable (open the popup on the site, tick the box, accept the permission), what it reads (media URLs and the page URL), and that it stays off until enabled per site. PRIVACY: one row in the host-access section; no all-site permission is requested.

- [x] **Step 4: Run the test**

Run: `node tests/test_docs_autodetect.js`
Expected: PASS.

- [x] **Step 5: Commit**

```bash
git add README.md README.en.md PRIVACY.md tests/test_docs_autodetect.js
git commit -m "docs: per-site auto-detect and what it reads"
```

---

## Out of scope

- **#24 RTL for all websites**: not a SaveZone feature. The extension is YouTube-scoped by design; making Claude and other sites RTL is a separate extension. Close with that explanation.
- **#13 content.js refactor**: a 4,677-line mechanical split with no user-visible outcome. It needs its own plan after these tracks land: first decide the module boundaries (storage, session, audio, UI, navigation), then extract one module per PR, each verified by the 19 node suites and the Chrome e2e. Do not mix it into any track above.

## Sequencing

1. Track A (engine) — one PR, highest risk, no UI.
2. Track B — one PR.
3. Track C — one PR; bumps the version.
4. Tracks D and E — one PR each, small.
5. Track F — three PRs (background, detect.js, popup + docs) or one PR if reviewed together.
6. Close #24 with the out-of-scope note; keep #13 as the separate plan.
