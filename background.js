/**
 * SaveZone - Background Service Worker (Manifest V3)
 * Keeps tab-scoped playback state so popup/session data stays correct while
 * unrelated YouTube tabs navigate.
 */

const DEBUG = false;
const _console = console;
function debugLog(...args) {
  if (DEBUG) _console.log(...args);
}

const API_BASE = 'http://127.0.0.1:18743';
const API_AUTH_TOKEN = 'savezone-local-2026';
const SESSION_STATES_KEY = 'sessionStates';
const LEGACY_SESSION_KEY = 'sessionState';
const LAST_ACTIVE_SESSION_TAB_KEY = 'lastActiveSessionTabId';

// Track which tabs currently have SaveZone audio active in memory for fast routing.
let activeAudioTabs = new Map(); // tabId -> { videoId, title, isPlaying, tabId, updatedAt }

// ---- Extension update notice (issue #5) ----
// One GitHub request a day at most. update_check.js holds the check and the
// copy; this file only owns the storage and the timing.
const UPDATE_NOTICE_KEY = 'sz_update_notice';
let updateCheckLoaded = null;

function ensureUpdateCheckLoaded() {
  if (typeof globalThis.checkExtensionUpdate === 'function') {
    return Promise.resolve();
  }
  if (!updateCheckLoaded) {
    // A module service worker cannot importScripts(); a dynamic import is the
    // way to load the second file. A failure leaves the notice off, not broken.
    updateCheckLoaded = import('./update_check.js').catch(() => {});
  }
  return updateCheckLoaded;
}

async function maybeCheckExtensionUpdate(now) {
  if (typeof globalThis.checkExtensionUpdate !== 'function') return null;
  const at = typeof now === 'number' ? now : Date.now();
  let stored = null;
  try {
    const got = await chrome.storage.local.get(UPDATE_NOTICE_KEY);
    stored = (got && got[UPDATE_NOTICE_KEY]) || null;
  } catch (e) {
    stored = null;
  }
  if (stored && !globalThis.shouldCheckForUpdate(stored, at)) return stored;
  try {
    const notice = await globalThis.checkExtensionUpdate({
      fetchImpl: (url, options) => fetch(url, options),
      currentVersion: chrome.runtime.getManifest().version,
      now: at,
    });
    await chrome.storage.local.set({ [UPDATE_NOTICE_KEY]: notice });
    return notice;
  } catch (e) {
    return stored;
  }
}

ensureUpdateCheckLoaded()
  .then(() => maybeCheckExtensionUpdate())
  .catch(() => {});

// ---- Page detector, one origin at a time (#21) ----
// Nothing runs on a site until the user ticks the box there and accepts the
// host permission. The origin list is stored so a restarted worker restores it.
const AUTODETECT_KEY = 'sz_autodetect_origins';
const DETECT_SCRIPT_PREFIX = 'savezone-detect:';

function normalizeDetectOrigin(value) {
  try {
    const url = new URL(String(value || ''));
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
    return url.origin;
  } catch (e) {
    return null;
  }
}

async function getAutodetectOrigins() {
  try {
    const got = await chrome.storage.local.get(AUTODETECT_KEY);
    const list = got && got[AUTODETECT_KEY];
    return Array.isArray(list) ? list.filter((item) => typeof item === 'string') : [];
  } catch (e) {
    return [];
  }
}

async function registerDetectScript(origin) {
  const id = DETECT_SCRIPT_PREFIX + origin;
  const existing = await chrome.scripting.getRegisteredContentScripts({ ids: [id] });
  if (existing && existing.length) return;
  await chrome.scripting.registerContentScripts([{
    id,
    matches: [`${origin}/*`],
    js: ['detect.js'],
    runAt: 'document_idle',
  }]);
}

async function restoreAutodetectScripts() {
  for (const origin of await getAutodetectOrigins()) {
    try {
      await registerDetectScript(origin);
    } catch (e) {
      // The permission was revoked since it was stored; forget the origin.
      const left = (await getAutodetectOrigins()).filter((item) => item !== origin);
      await chrome.storage.local.set({ [AUTODETECT_KEY]: left });
    }
  }
}

// ---- Engine auto-start (native messaging host, no visible window) ----
const NATIVE_HOST = 'com.savezone.launcher';
let ensureEnginePromise = null;
let lastEnsureFailureAt = 0;

async function pingEngine() {
  try {
    const r = await fetch(`${API_BASE}/ping`, { cache: 'no-store' });
    return r.ok;
  } catch (e) {
    return false;
  }
}

function startEngineViaNative() {
  return new Promise((resolve) => {
    let port;
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try { port && port.disconnect(); } catch (e) { /* already closed */ }
      resolve(value);
    };
    const timer = setTimeout(() => finish({ ok: false, reason: 'timeout' }), 35000);
    try {
      port = chrome.runtime.connectNative(NATIVE_HOST);
    } catch (e) {
      finish({ ok: false, reason: 'native_unavailable' });
      return;
    }
    port.onMessage.addListener((m) => finish(m && typeof m === 'object' ? m : { ok: false, reason: 'bad_reply' }));
    port.onDisconnect.addListener(() => {
      const err = chrome.runtime.lastError;
      finish({ ok: false, reason: err ? err.message : 'disconnected' });
    });
    try { port.postMessage({ cmd: 'start' }); } catch (e) { finish({ ok: false, reason: 'post_failed' }); }
  });
}

function ensureEngine() {
  if (ensureEnginePromise) return ensureEnginePromise;
  ensureEnginePromise = (async () => {
    if (await pingEngine()) return { ok: true, already: true };
    // Do not hammer the host when it is not installed or the runtime is broken.
    if (Date.now() - lastEnsureFailureAt < 20000) return { ok: false, reason: 'recently_failed' };
    const result = await startEngineViaNative();
    if (!result.ok) {
      lastEnsureFailureAt = Date.now();
      return result;
    }
    for (let i = 0; i < 30; i += 1) {
      if (await pingEngine()) return { ok: true, started: true };
      await new Promise((r) => setTimeout(r, 500));
    }
    lastEnsureFailureAt = Date.now();
    return { ok: false, reason: 'engine_did_not_answer' };
  })().finally(() => { ensureEnginePromise = null; });
  return ensureEnginePromise;
}

function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set('X-SaveZone-Auth', API_AUTH_TOKEN);
  const doFetch = () => fetch(`${API_BASE}${path}`, { ...options, headers });
  return doFetch().catch(async (error) => {
    if (error instanceof TypeError) {
      const started = await ensureEngine();
      if (started.ok) return doFetch();
    }
    throw error;
  });
}


// ---- Offscreen audio host (keeps media requests in the extension origin) ----
let offscreenCreating = null;
async function hasOffscreenDocument() {
  if (!chrome.offscreen) return false;
  try {
    if (chrome.runtime.getContexts) {
      const ctx = await chrome.runtime.getContexts({ contextTypes: ['OFFSCREEN_DOCUMENT'] });
      return ctx.length > 0;
    }
  } catch (e) { /* fall through */ }
  return false;
}
async function ensureOffscreenDocument() {
  if (!chrome.offscreen) throw new Error('Offscreen audio is not supported by this browser version');
  if (await hasOffscreenDocument()) return;
  if (!offscreenCreating) {
    offscreenCreating = chrome.offscreen.createDocument({
      url: 'offscreen.html',
      reasons: ['AUDIO_PLAYBACK'],
      justification: 'Play SaveZone audio from the local engine without the YouTube page loading local media.'
    }).catch((e) => {
      if (!/single offscreen|already exists/i.test(String((e && e.message) || e))) throw e;
    }).finally(() => { offscreenCreating = null; });
  }
  await offscreenCreating;
}
function toOffscreen(payload) {
  return chrome.runtime.sendMessage({ target: 'offscreen', ...payload });
}
async function handleAudioCommand(msg, sender) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  if (tabId === null) return { ok: false, error: 'Audio commands must come from a tab' };
  const id = msg.op === 'probe' ? 'probe' : `${tabId}|${msg.id}`;
  const { type, ...rest } = msg;
  const needsDoc = msg.op === 'probe' || msg.op === 'src';
  if (needsDoc) await ensureOffscreenDocument();
  if (msg.op === 'src') {
    // One player per tab: a new source replaces whatever this tab was playing,
    // including an element a previous page load of the same tab left behind.
    try { await toOffscreen({ op: 'destroyPrefix', prefix: `${tabId}|`, except: id }); } catch (e) { /* ignore */ }
  }
  else if (!(await hasOffscreenDocument())) {
    return msg.op === 'destroy' || msg.op === 'pause' || msg.op === 'props'
      ? { ok: true } : { ok: true, lost: true };
  }
  const res = await toOffscreen({ ...rest, id });
  return res || { ok: false, error: 'No response from the audio page' };
}
async function destroyTabAudio(tabId) {
  try {
    if (await hasOffscreenDocument()) await toOffscreen({ op: 'destroyPrefix', prefix: `${tabId}|` });
  } catch (e) { /* ignore */ }
}

function isEngineUnreachableError(error) {
  if (!error || error.name === 'AbortError') return false;
  if (error instanceof TypeError) return true;
  const msg = String(error.message || '').toLowerCase();
  return msg.includes('failed to fetch') || msg.includes('networkerror');
}

// Storage can fail while the worker is being torn down; a rejected promise
// there kills the message handler that awaited it.
async function safeStorageGet(keys) {
  try {
    return (await chrome.storage.local.get(keys)) || {};
  } catch (error) {
    return {};
  }
}

async function safeStorageSet(items) {
  try {
    await chrome.storage.local.set(items);
    return true;
  } catch (error) {
    return false;
  }
}

async function getSessionStates() {
  const result = await safeStorageGet([SESSION_STATES_KEY, LEGACY_SESSION_KEY]);
  const sessionStates = result[SESSION_STATES_KEY];
  if (sessionStates && typeof sessionStates === 'object') {
    return sessionStates;
  }

  if (result[LEGACY_SESSION_KEY] && typeof result[LEGACY_SESSION_KEY] === 'object') {
    return { legacy: result[LEGACY_SESSION_KEY] };
  }

  return {};
}

async function setSessionStates(sessionStates) {
  await safeStorageSet({ [SESSION_STATES_KEY]: sessionStates });
  try {
    await chrome.storage.local.remove(LEGACY_SESSION_KEY);
  } catch (error) {
    /* nothing to migrate away from */
  }
}

async function updateSessionStateForTab(tabId, updater) {
  const sessionStates = await getSessionStates();
  const currentState = sessionStates[String(tabId)] || null;
  const nextState = updater(currentState);

  if (nextState) {
    sessionStates[String(tabId)] = nextState;
  } else {
    delete sessionStates[String(tabId)];
  }

  await setSessionStates(sessionStates);
  return nextState;
}

async function removeSessionStateForTab(tabId) {
  const sessionStates = await getSessionStates();
  delete sessionStates[String(tabId)];
  await setSessionStates(sessionStates);

  const lastActive = await safeStorageGet(LAST_ACTIVE_SESSION_TAB_KEY);
  if (lastActive[LAST_ACTIVE_SESSION_TAB_KEY] === tabId) {
    await chrome.storage.local.remove(LAST_ACTIVE_SESSION_TAB_KEY);
  }
}

async function setLastActiveSessionTab(tabId) {
  await safeStorageSet({ [LAST_ACTIVE_SESSION_TAB_KEY]: tabId });
}

async function getPreferredSessionForPopup() {
  const [storageResult, tabResult] = await Promise.all([
    safeStorageGet([SESSION_STATES_KEY, LEGACY_SESSION_KEY, LAST_ACTIVE_SESSION_TAB_KEY]),
    chrome.tabs.query({ active: true, currentWindow: true })
  ]);

  const sessionStates = storageResult[SESSION_STATES_KEY] || {};
  const activeTab = tabResult[0];

  if (activeTab?.id != null) {
    const activeSession = sessionStates[String(activeTab.id)];
    if (activeSession) {
      return activeSession;
    }
  }

  const lastActiveTabId = storageResult[LAST_ACTIVE_SESSION_TAB_KEY];
  if (lastActiveTabId != null) {
    const lastActiveSession = sessionStates[String(lastActiveTabId)];
    if (lastActiveSession) {
      return lastActiveSession;
    }
  }

  const trackedActiveTabId = Array.from(activeAudioTabs.values())
    .sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0]?.tabId;
  if (trackedActiveTabId != null) {
    const trackedSession = sessionStates[String(trackedActiveTabId)];
    if (trackedSession) {
      return trackedSession;
    }
  }

  return storageResult[LEGACY_SESSION_KEY] || null;
}

async function pruneActiveAudioTabs() {
  if (activeAudioTabs.size === 0) return;

  const tabs = await chrome.tabs.query({});
  const validTabs = new Map(tabs.map(tab => [tab.id, tab]));

  for (const [tabId] of activeAudioTabs.entries()) {
    const tab = validTabs.get(tabId);
    if (!tab || !tab.url || !tab.url.includes('youtube.com')) {
      activeAudioTabs.delete(tabId);
    }
  }
}

async function getOtherActiveTabs(currentTabId) {
  await pruneActiveAudioTabs();

  const tabs = await chrome.tabs.query({});
  const tabMap = new Map(tabs.map(tab => [tab.id, tab]));
  const otherTabs = [];

  for (const [tabId, info] of activeAudioTabs.entries()) {
    if (tabId === currentTabId) continue;
    const tab = tabMap.get(tabId);
    if (!tab || !tab.url || !tab.url.includes('youtube.com')) continue;
    otherTabs.push({
      tabId,
      title: info.title || tab.title || 'YouTube'
    });
  }

  return otherTabs;
}

function trackedPlayerTabId() {
  let best = null;
  for (const [tabId, info] of activeAudioTabs.entries()) {
    const candidate = { tabId, isPlaying: !!(info && info.isPlaying), updatedAt: (info && info.updatedAt) || 0 };
    if (!best) { best = candidate; continue; }
    if (candidate.isPlaying !== best.isPlaying) {
      if (candidate.isPlaying) best = candidate;
      continue;
    }
    if (candidate.updatedAt > best.updatedAt) best = candidate;
  }
  return best ? best.tabId : null;
}

// The popup can only reach the content script of the tab it was opened on.
// Opened on any other site it has no such tab, while the player keeps running
// in its own YouTube tab, so transport commands (volume, speed, play/pause,
// skip, seek) come here and get delivered to the tab that is playing.
async function forwardPlayerCommand(payload) {
  if (!payload || typeof payload.type !== 'string') return 0;
  await pruneActiveAudioTabs();
  const targets = new Set();
  if (payload.type === 'VOLUME' || payload.type === 'SET_SPEED') {
    // Preferences: every tab that plays with the extension should follow.
    for (const tabId of activeAudioTabs.keys()) targets.add(tabId);
  }
  const main = trackedPlayerTabId();
  if (main !== null) targets.add(main);
  if (targets.size === 0) {
    const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (active && active.url && active.url.includes('youtube.com')) targets.add(active.id);
  }
  if (targets.size === 0) {
    const tabs = await chrome.tabs.query({ url: '*://*.youtube.com/*' });
    for (const tab of tabs || []) targets.add(tab.id);
  }
  let sent = 0;
  for (const tabId of targets) {
    try {
      await chrome.tabs.sendMessage(tabId, payload);
      sent += 1;
    } catch (error) {
      // the tab closed between the lookup and the send
    }
  }
  return sent;
}

async function pauseOtherTrackedTabs(exceptTabId) {
  await pruneActiveAudioTabs();

  const promises = [];
  for (const tabId of activeAudioTabs.keys()) {
    if (tabId === exceptTabId) continue;
    promises.push(chrome.tabs.sendMessage(tabId, { type: 'PAUSE' }).catch(() => {}));
  }
  await Promise.all(promises);
}

function extractVideoId(url) {
  try {
    const parsed = new URL(url);
    const pathname = parsed.pathname;

    if (pathname.startsWith('/watch')) {
      return parsed.searchParams.get('v');
    }

    const match = pathname.match(/^\/(?:shorts|v|embed|e)\/([a-zA-Z0-9_-]{11})/);
    if (match) return match[1];

    return null;
  } catch {
    return null;
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message && message.type === 'ENSURE_ENGINE') {
    ensureEngine().then(sendResponse, (e) => sendResponse({ ok: false, reason: String(e && e.message || e) }));
    return true;
  }
  if (message && message.type === 'GET_UPDATE_NOTICE') {
    ensureUpdateCheckLoaded()
      .then(() => maybeCheckExtensionUpdate())
      .then((notice) => sendResponse({ notice }))
      .catch(() => sendResponse({ notice: null }));
    return true;
  }
  if (message && message.type === 'ENABLE_AUTODETECT') {
    const origin = normalizeDetectOrigin(message.origin);
    if (!origin) {
      sendResponse({ ok: false, reason: 'bad_origin' });
      return true;
    }
    (async () => {
      await registerDetectScript(origin);
      const origins = await getAutodetectOrigins();
      if (!origins.includes(origin)) origins.push(origin);
      await chrome.storage.local.set({ [AUTODETECT_KEY]: origins });
      sendResponse({ ok: true, origins });
    })().catch((e) => sendResponse({ ok: false, reason: String(e && e.message || e) }));
    return true;
  }
  if (message && message.type === 'DISABLE_AUTODETECT') {
    const origin = normalizeDetectOrigin(message.origin);
    if (!origin) {
      sendResponse({ ok: false, reason: 'bad_origin' });
      return true;
    }
    (async () => {
      try {
        await chrome.scripting.unregisterContentScripts({ ids: [DETECT_SCRIPT_PREFIX + origin] });
      } catch (e) {
        // It was not registered; the stored list is what matters.
      }
      const origins = (await getAutodetectOrigins()).filter((item) => item !== origin);
      await chrome.storage.local.set({ [AUTODETECT_KEY]: origins });
      sendResponse({ ok: true, origins });
    })().catch((e) => sendResponse({ ok: false, reason: String(e && e.message || e) }));
    return true;
  }
  if (message && message.type === 'GET_AUTODETECT') {
    getAutodetectOrigins()
      .then((origins) => sendResponse({ origins }))
      .catch(() => sendResponse({ origins: [] }));
    return true;
  }
  if (message.type === 'REGISTER_AUDIO_TAB') {
    const tabId = sender.tab?.id;
    if (tabId == null) {
      sendResponse({ success: false });
      return true;
    }

    activeAudioTabs.set(tabId, {
      videoId: message.videoId,
      title: message.title,
      isPlaying: true,
      tabId,
      updatedAt: Date.now()
    });
    setLastActiveSessionTab(tabId).catch(() => {});
    sendResponse({ success: true });
  }

  else if (message.type === 'PLAYER_COMMAND') {
    forwardPlayerCommand(message.payload)
      .then((sent) => sendResponse({ success: true, sent }))
      .catch(() => sendResponse({ success: false, sent: 0 }));
    return true;
  }

  else if (message.type === 'UNREGISTER_AUDIO_TAB') {
    const tabId = sender.tab?.id;
    if (tabId != null) {
      activeAudioTabs.delete(tabId);
      removeSessionStateForTab(tabId).catch(() => {});
    }
    sendResponse({ success: true });
  }

  else if (message.type === 'GET_OTHER_ACTIVE_TABS') {
    getOtherActiveTabs(message.currentTabId)
      .then(tabs => sendResponse({ tabs }))
      .catch(() => sendResponse({ tabs: [] }));
    return true;
  }

  else if (message.type === 'PAUSE_OTHER_TABS') {
    pauseOtherTrackedTabs(message.exceptTabId)
      .then(() => sendResponse({ success: true }))
      .catch(() => sendResponse({ success: false }));
    return true;
  }

  else if (message.type === 'SET_AUDIO') {
    const tabId = sender.tab?.id;
    if (tabId == null) {
      sendResponse({ success: false });
      return true;
    }

    const sessionState = {
      tabId,
      audioUrl: message.audioUrl,
      videoId: message.videoId,
      title: message.title || 'YouTube Audio',
      artist: message.artist || '',
      bitrate: message.bitrate || 128,
      formats: message.formats || [],
      currentFormatId: message.currentFormatId || null,
      audioLanguages: message.audioLanguages || [],
      isPlaying: true,
      updatedAt: Date.now()
    };

    updateSessionStateForTab(tabId, () => sessionState)
      .then(() => {
        activeAudioTabs.set(tabId, {
          videoId: sessionState.videoId,
          title: sessionState.title,
          isPlaying: true,
          tabId,
          updatedAt: sessionState.updatedAt
        });
        return setLastActiveSessionTab(tabId);
      })
      .then(() => chrome.runtime.sendMessage({
        type: 'AUDIO_UPDATED',
        ...sessionState
      }).catch(() => {}))
      .finally(() => sendResponse({ success: true }));

    return true;
  }

  else if (message.type === 'HEARTBEAT') {
    const seconds = message.seconds || 0;
    const bitrate = message.bitrate || 128;
    const bytesUsed = (bitrate * 1000 / 8) * seconds;
    const today = new Date().toISOString().split('T')[0];

    chrome.storage.local.get(['usageHistory'], (result) => {
      const history = result.usageHistory || {};
      if (!history[today]) {
        history[today] = { duration: 0, used: 0 };
      }
      history[today].duration = (history[today].duration || 0) + seconds;
      history[today].used = (history[today].used || 0) + bytesUsed;

      // An unhandled rejection here used to be the only trace of a lost stat.
      chrome.storage.local.set({ usageHistory: history })
        .catch((error) => console.warn('[SaveZone] could not save usage history:', error && error.name));

      let totalDur = 0;
      let totalUsed = 0;
      for (const date in history) {
        totalDur += history[date].duration;
        totalUsed += (history[date].used || 0);
      }

      chrome.runtime.sendMessage({
        type: 'STATS_UPDATED',
        bandwidthUsed: totalUsed,
        durationListened: totalDur,
        history
      }).catch(() => {});

      sendResponse({ success: true });
    });

    return true;
  }

  else if (message.type === 'GET_CURRENT_AUDIO') {
    Promise.all([
      chrome.storage.local.get(['usageHistory']),
      getPreferredSessionForPopup()
    ]).then(([usageResult, session]) => {
      const history = usageResult.usageHistory || {};
      let totalDur = 0;
      let totalUsed = 0;
      for (const date in history) {
        totalDur += history[date].duration;
        totalUsed += (history[date].used || 0);
      }

      sendResponse({
        audioUrl: session?.audioUrl || null,
        videoId: session?.videoId || null,
        title: session?.title || 'YouTube Audio',
        artist: session?.artist || '',
        isPlaying: session?.isPlaying || false,
        formats: session?.formats || [],
        currentFormatId: session?.currentFormatId || null,
        audioLanguages: session?.audioLanguages || [],
        bandwidthUsed: totalUsed,
        durationListened: totalDur,
        history
      });
    }).catch(() => sendResponse({
      audioUrl: null,
      videoId: null,
      title: 'YouTube Audio',
      artist: '',
      isPlaying: false,
      formats: [],
      currentFormatId: null,
      bandwidthUsed: 0,
      durationListened: 0,
      history: {}
    }));
    return true;
  }

  else if (message.type === 'TOGGLE_PLAY') {
    const tabId = sender.tab?.id;
    if (tabId == null) {
      sendResponse({ success: false });
      return true;
    }

    updateSessionStateForTab(tabId, (currentState) => {
      if (!currentState) return currentState;
      return {
        ...currentState,
        isPlaying: message.isPlaying,
        updatedAt: Date.now()
      };
    }).then((nextState) => {
      if (nextState) {
        const activeTab = activeAudioTabs.get(tabId);
        if (activeTab) {
          activeAudioTabs.set(tabId, {
            ...activeTab,
            isPlaying: message.isPlaying,
            updatedAt: Date.now()
          });
        }
        if (message.isPlaying) {
          setLastActiveSessionTab(tabId).catch(() => {});
        }
        chrome.runtime.sendMessage({
          type: 'PLAY_STATE_CHANGED',
          isPlaying: message.isPlaying
        }).catch(() => {});
      }
      sendResponse({ success: true });
    }).catch(() => sendResponse({ success: false }));
    return true;
  }

  else if (message.type === 'SEEK_NATIVE_PLAYER') {
    const time = message.time;
    const tabId = sender.tab?.id;
    if (!tabId) {
      sendResponse({ success: false });
      return true;
    }

    chrome.scripting.executeScript({
      target: { tabId },
      world: 'MAIN',
      func: (seekTime) => {
        try {
          const style = document.getElementById('yt-audio-block-style');
          if (style) style.remove();

          const player = document.getElementById('movie_player');
          if (player && typeof player.seekTo === 'function') {
            player.seekTo(seekTime, true);
            player.playVideo();

            let checks = 0;
            const monitor = setInterval(() => {
              checks++;
              const vid = document.querySelector('video');
              if (!vid || checks > 10) {
                clearInterval(monitor);
                return;
              }
              if (Math.abs(vid.currentTime - seekTime) > 2) {
                player.seekTo(seekTime, true);
              } else {
                clearInterval(monitor);
              }
            }, 300);
          } else {
            const v = document.querySelector('video');
            if (v) {
              v.currentTime = seekTime;
              v.play();
            }
          }
        } catch (e) {
          console.warn('SEEK_NATIVE_PLAYER failed:', e);
        }
      },
      args: [time]
    }).then(() => sendResponse({ success: true }))
      .catch(() => sendResponse({ success: false }));

    return true;
  }

  else if (message.type === 'SET_NATIVE_VOLUME_UI') {
    const tabId = sender.tab?.id;
    if (!tabId) {
      sendResponse({ success: false });
      return true;
    }

    const volumePercent = Math.max(0, Math.min(100, Number(message.volumePercent) || 0));
    const muted = Boolean(message.muted) || volumePercent === 0;

    chrome.scripting.executeScript({
      target: { tabId },
      world: 'MAIN',
      func: (volPct, shouldMute) => {
        try {
          const vol = Math.max(0, Math.min(100, Number(volPct) || 0));
          const mute = Boolean(shouldMute) || vol === 0;

          const player = document.getElementById('movie_player');
          if (player) {
            if (typeof player.setVolume === 'function') {
              player.setVolume(vol);
            }
            if (mute) {
              if (typeof player.mute === 'function') player.mute();
              if (typeof player.setMuted === 'function') player.setMuted(true);
            } else {
              if (typeof player.unMute === 'function') player.unMute();
              if (typeof player.setMuted === 'function') player.setMuted(false);
            }
          }

          const video = document.querySelector('video.html5-main-video') || document.querySelector('video');
          if (video) {
            video.volume = vol / 100;
            video.muted = mute;
            try {
              video.dispatchEvent(new Event('volumechange'));
            } catch (_e) {
              // no-op
            }
          }
        } catch (e) {
          console.warn('SET_NATIVE_VOLUME_UI failed:', e);
        }
      },
      args: [volumePercent, muted]
    }).then(() => sendResponse({ success: true }))
      .catch(() => sendResponse({ success: false }));

    return true;
  }

  else if (message.type === 'DOWNLOAD_VIDEO') {
    const { videoId, formatId, filename } = message;
    const params = new URLSearchParams();
    if (formatId != null) params.set('format_id', formatId);
    if (filename) params.set('filename', filename);

    apiFetch(`/start_download/${videoId}?${params.toString()}`)
      .then(r => r.json())
      .then(data => {
        sendResponse({
          success: true,
          downloadId: data.download_id,
          status: data.status,
          renamed_old: data.renamed_old
        });
      })
      .catch(e => {
        sendResponse({
          success: false,
          error: e.message,
          engineOffline: isEngineUnreachableError(e)
        });
      });

    return true;
  }

  else if (message.type === 'DOWNLOAD_LINK') {
    const { url, formatId, filename, cookies } = message;
    const params = new URLSearchParams();
    params.set('url', url);
    if (formatId != null) params.set('format_id', formatId);
    if (filename) params.set('filename', filename);
    // A link the user refused cookies for is downloaded with no cookiefile at
    // all, so the saved session for that site is not used for it.
    params.set('cookies', cookies === 0 || cookies === false ? '0' : '1');

    apiFetch(`/link/start?${params.toString()}`)
      .then(r => r.json())
      .then(data => {
        if (data.detail) {
          sendResponse({ success: false, error: String(data.detail) });
          return;
        }
        sendResponse({
          success: true,
          downloadId: data.download_id,
          status: data.status,
          renamed_old: data.renamed_old
        });
      })
      .catch(e => {
        sendResponse({
          success: false,
          error: e.message,
          engineOffline: isEngineUnreachableError(e)
        });
      });

    return true;
  }

  else if (message.type === 'GET_ACTIVE_DOWNLOADS') {
    Promise.allSettled([
      apiFetch('/downloads/status').then(r => r.json()),
      apiFetch('/playlist/batches').then(r => r.json()),
    ])
      .then(([dlResult, batchResult]) => {
        const dlData = dlResult.status === 'fulfilled' ? dlResult.value : null;
        const batchData = batchResult.status === 'fulfilled' ? batchResult.value : null;
        sendResponse({
          downloads: dlData?.downloads || [],
          batches: batchData?.batches || [],
          engineOffline: dlResult.status === 'rejected'
        });
      });
    return true;
  }

  else if (message.type === 'GLOBAL_STATE_CHANGED') {
    const isEnabled = message.enabled;
    chrome.tabs.query({ url: '*://*.youtube.com/*' }, (tabs) => {
      tabs.forEach(tab => {
        chrome.tabs.sendMessage(tab.id, { type: 'GLOBAL_STATE_CHANGED', enabled: isEnabled }).catch(() => {});
      });
    });
    sendResponse({ success: true });
    return true;
  }

  else if (message.type === 'TOGGLE_ENABLED_FROM_MINIPLAYER') {
    chrome.runtime.sendMessage({ type: 'REQUEST_TOGGLE_FROM_MINIPLAYER', tabId: sender.tab?.id }).catch(() => {});
    sendResponse({ success: true });
    return true;
  }

  else if (message.type === 'REQUEST_TOGGLE_FROM_MINIPLAYER') {
    sendResponse({ success: true });
    return true;
  }

  else if (message.type === 'OPEN_POPUP') {
    chrome.action.openPopup().catch(() => {
      debugLog('Cannot open popup programmatically - user must click extension icon');
    });
    sendResponse({ success: true });
    return true;
  }

  else if (message.type === 'RESET_TAB_AUDIO') {
    // Sent by a content script on load and on pagehide: whatever this tab was
    // playing belongs to a document that is gone or going.
    const resetTabId = sender && sender.tab ? sender.tab.id : null;
    if (resetTabId === null) {
      sendResponse({ success: false });
      return true;
    }
    destroyTabAudio(resetTabId).then(
      () => sendResponse({ success: true }),
      () => sendResponse({ success: false })
    );
    return true;
  }

  else if (message.type === 'RA_CMD') {
    handleAudioCommand(message, sender)
      .then(sendResponse)
      .catch((e) => sendResponse({ ok: false, error: String((e && e.message) || e) }));
    return true;
  }

  else if (message.type === 'RA_EVT') {
    // Event from the offscreen audio page; route it to the owning tab.
    const sep = String(message.id || '').indexOf('|');
    if (sep > 0 && !sender.tab) {
      const tabId = Number(message.id.slice(0, sep));
      chrome.tabs.sendMessage(tabId, { ...message, id: message.id.slice(sep + 1) }).catch(() => {});
    }
    return false;
  }

  else if (message.type === 'ENGINE_FETCH') {
    // Relay engine requests for content scripts. Page-context fetches to
    // http://127.0.0.1 can be blocked by Brave's local-network/mixed-content
    // policies ("Unsafe attempt to load URL"); the extension context with
    // host_permissions is exempt.
    apiFetch(message.path)
      .then(async (r) => {
        const body = await r.text();
        sendResponse({
          ok: r.ok,
          status: r.status,
          contentType: r.headers.get('content-type') || '',
          body
        });
      })
      .catch((e) => {
        sendResponse({
          ok: false,
          status: 0,
          contentType: '',
          body: '',
          error: String((e && e.message) || e),
          engineOffline: isEngineUnreachableError(e)
        });
      });

    return true;
  }

  // Unhandled message types: return false so the sender's promise resolves
  // immediately instead of hanging until "message port closed".
  return false;
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  // A document load in the tab means the previous document is gone; its
  // offscreen audio must not keep streaming under the new page.
  if (changeInfo.status === 'loading') destroyTabAudio(tabId);
  if (!changeInfo.url || !changeInfo.url.includes('youtube.com')) return;

  const currentVideoId = extractVideoId(changeInfo.url);

  getSessionStates()
    .then(sessionStates => {
      const existingSession = sessionStates[String(tabId)];
      if (!existingSession) return;

      if (!currentVideoId || currentVideoId !== existingSession.videoId) {
        activeAudioTabs.delete(tabId);
        return removeSessionStateForTab(tabId);
      }
    })
    .catch(() => {});
});

chrome.tabs.onRemoved.addListener((tabId) => {
  destroyTabAudio(tabId);
  activeAudioTabs.delete(tabId);
  removeSessionStateForTab(tabId).catch(() => {});
});


// Keyboard shortcuts (#12): the browser names the command, the page runs the
// same action its button does. A tab with no SaveZone content script just
// fails quietly.
const OPEN_SETTINGS_FLAG = 'sz_open_settings';

async function openSaveZoneSettings() {
  try {
    await chrome.storage.local.set({ [OPEN_SETTINGS_FLAG]: true });
  } catch (e) { /* the query fallback carries the request too */ }
  try {
    await chrome.action.openPopup();
    return;
  } catch (e) {
    // Chrome before 127 cannot open the popup from a command.
  }
  try {
    await chrome.tabs.create({
      url: chrome.runtime.getURL('popup.html') + '?open=settings',
    });
  } catch (e) { /* nothing else to try */ }
}

if (chrome.commands && chrome.commands.onCommand) {
  chrome.commands.onCommand.addListener(async (command) => {
    if (command === 'open-settings') {
      await openSaveZoneSettings();
      return;
    }
    try {
      const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      const tab = tabs && tabs[0];
      if (!tab || tab.id == null) return;
      await chrome.tabs.sendMessage(tab.id, { type: 'SHORTCUT', command });
    } catch (e) { /* the active tab is not a SaveZone page */ }
  });
}

// A restarted worker has no registered scripts until this runs.
restoreAutodetectScripts().catch(() => {});

// Bring the engine up as soon as the browser starts, so it is ready before the first video.
chrome.runtime.onStartup.addListener(() => { ensureEngine().catch(() => {}); });
chrome.runtime.onInstalled.addListener(() => { ensureEngine().catch(() => {}); });
