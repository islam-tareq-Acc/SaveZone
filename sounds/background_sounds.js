// Removed from background.js in 1.9.19: the message branches, the download
// watch and the tone plumbing. See sounds/README.md.

  else if (message.type === 'TEST_TONE') {
    // The settings switch uses this so it tests the real path - the same
    // offscreen document the completion chime uses.
    playNotificationTone(message.kind || 'done')
      .then((result) => sendResponse(result))
      .catch((error) => sendResponse({ ok: false, reason: String(error && error.message) }));
    return true;
  }

  else if (message.type === 'WATCH_DOWNLOADS') {
    // The popup says a download just started (fresh) or is running. Idempotent.
    startDownloadWatch({ fresh: !!message.fresh }).catch(() => {});
    sendResponse({ success: true });
    return true;
  }

  // Any message is a chance to resume a watch that outlived the worker.
  resumeDownloadWatchIfNeeded();



// ---- appended block, removed from the end of background.js ----
// ---- Download completion tones ------------------------------------------
// A download outlives the popup, and a service worker sleeps between events,
// so the background holds a long-poll open on the engine: the pending request
// keeps the worker awake and answers the moment a download reaches a terminal
// state. One tone per download id, ever.
const DOWNLOAD_WATCH_STATE_KEY = 'szDownloadWatch';
const WATCH_POLL_TIMEOUT_SECONDS = 25;
const WATCH_MAX_MS = 2 * 60 * 60 * 1000;
const TERMINAL_STATES = ['finished', 'already_exists', 'error', 'cancelled'];

let downloadWatchRunning = false;

async function notificationSoundsEnabled() {
  const prefs = await safeStorageGet('notificationSounds');
  return prefs.notificationSounds !== false;   // on unless he turned it off
}

let toneFailureLogged = false;

async function playNotificationTone(kind) {
  if (!(await notificationSoundsEnabled())) return { ok: false, reason: 'sounds are off' };
  try {
    await ensureOffscreenDocument();
    const result = await toOffscreen({ op: 'tone', kind });
    if (result && result.ok) return { ok: true, reason: '' };
    const reason = (result && result.reason) || 'the tone did not play';
    // Say it once in the console and keep it where the popup can show it: a
    // sound that silently fails is the bug this whole change is fixing.
    if (!toneFailureLogged) {
      toneFailureLogged = true;
      console.warn('[SaveZone] notification sound could not play:', reason);
    }
    await safeStorageSet({ notificationSoundError: reason });
    return { ok: false, reason };
  } catch (error) {
    const reason = String((error && error.message) || error);
    await safeStorageSet({ notificationSoundError: reason });
    return { ok: false, reason };
  }
}

async function readWatchState() {
  const stored = await safeStorageGet(DOWNLOAD_WATCH_STATE_KEY);
  const state = stored[DOWNLOAD_WATCH_STATE_KEY];
  if (state && typeof state === 'object') {
    return {
      watching: !!state.watching,
      watermark: Number(state.watermark) || 0,
      notified: Array.isArray(state.notified) ? state.notified.slice(-50) : [],
      deadline: Number(state.deadline) || 0
    };
  }
  return { watching: false, watermark: 0, notified: [], deadline: 0 };
}

async function writeWatchState(state) {
  await safeStorageSet({ [DOWNLOAD_WATCH_STATE_KEY]: state });
}

async function startDownloadWatch({ fresh = false } = {}) {
  const state = await readWatchState();
  const now = Date.now() / 1000;
  state.watching = true;
  state.deadline = Date.now() + WATCH_MAX_MS;
  // A watch started because a download just began looks one minute back, so a
  // download that finished while the popup was closing still chimes. Any other
  // watch - the popup merely opening - starts at now, so it cannot replay a
  // completion the user has already heard.
  const lookback = fresh ? 60 : 0;
  state.watermark = Math.max(0, now - lookback);
  try {
    const response = await apiFetch('/downloads/status', { cache: 'no-store' });
    if (response.ok) {
      const data = await response.json();
      for (const item of data.downloads || []) {
        const completed = Number(item.completedTime) || 0;
        if (TERMINAL_STATES.includes(item.state) && completed <= now - lookback && item.id
            && !state.notified.includes(item.id)) {
          state.notified.push(item.id);
        }
      }
      state.notified = state.notified.slice(-50);
    }
  } catch (error) {
    /* engine offline: the watch loop stops on its own */
  }
  await writeWatchState(state);
  runDownloadWatch();
}

async function stopDownloadWatch() {
  const state = await readWatchState();
  if (!state.watching) return;
  state.watching = false;
  await writeWatchState(state);
}

async function resumeDownloadWatchIfNeeded() {
  if (downloadWatchRunning) return;
  const state = await readWatchState();
  if (state.watching) runDownloadWatch();
}

async function runDownloadWatch() {
  if (downloadWatchRunning) return;
  downloadWatchRunning = true;
  let quietPolls = 0;
  try {
    while (true) {
      const state = await readWatchState();
      if (!state.watching) break;
      if (state.deadline && Date.now() > state.deadline) { await stopDownloadWatch(); break; }

      let payload = null;
      try {
        const response = await apiFetch(
          `/downloads/watch?since=${encodeURIComponent(state.watermark)}&timeout=${WATCH_POLL_TIMEOUT_SECONDS}`,
          { cache: 'no-store' }
        );
        if (!response.ok) throw new Error(`watch answered ${response.status}`);
        payload = await response.json();
      } catch (error) {
        // The engine is unreachable: nothing can finish, so stop asking.
        await stopDownloadWatch();
        break;
      }

      const finished = Array.isArray(payload.finished) ? payload.finished : [];
      let changed = false;
      for (const item of finished) {
        const id = String((item && item.id) || '');
        if (!id || state.notified.includes(id)) continue;
        state.notified.push(id);
        state.notified = state.notified.slice(-50);
        changed = true;
        await playNotificationTone(item.state === 'error' ? 'error' : 'done');
      }
      if (payload.now) { state.watermark = Number(payload.now) || state.watermark; changed = true; }
      if (changed) await writeWatchState(state);

      const active = Number(payload.active) || 0;
      // Two quiet polls in a row: nothing is downloading and nothing finished,
      // so the watch is over. Two, not one, because a download started a
      // second ago may not be listed by the engine yet.
      quietPolls = active === 0 && finished.length === 0 ? quietPolls + 1 : 0;
      if (quietPolls >= 2) { await stopDownloadWatch(); break; }
    }
  } finally {
    downloadWatchRunning = false;
  }
}
