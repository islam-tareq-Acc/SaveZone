const DEBUG = false;
const _console = console;
function debugLog(...args) {
  if (DEBUG) _console.log(...args);
}

let currentAudioInfo = null;
// The URL of the tab the popup was last looking at, so Diagnostics can name the
// video it is actually working on instead of whatever was cached first.
let activeTabUrlCache = null;
let isPlaying = false;
let displaySavedBytes = 0;
let displayDuration = 0;
let displayUsed = 0;
let usageHistory = {};
let currentRange = { preset: 'all', start: null, end: null };
let currentAudioLang = null;
let lastCopiedShareText = '';
let isMuted = false;
let previousVolume = 100;
let isRestricted = false;
let currentPlaylistId = null;
let playlistPageMode = false;
const playlistInfoCache = new Map(); // playlistId → {title, count, ts}
const API_BASE = 'http://127.0.0.1:18743';
const API_AUTH_TOKEN = 'savezone-local-2026';
const QUICK_SPEED_OPTIONS = ['0.25', '0.5', '0.75', '1', '1.25', '1.5', '2', '3'];
const ENGINE_OFFLINE_TOAST_COOLDOWN_MS = 8000;
// The engine answers in milliseconds when it is healthy, but /formats and
// /link/formats run yt-dlp and can take half a minute on a long video. A
// request that never comes back used to hang the popup with no message at all.
const API_DEFAULT_TIMEOUT_MS = 60000;
let storageErrorReported = false;
let lastEngineOfflineToastAt = 0;

// ── Helpers ──────────────────────────────────────────────

let engineAutoStart = null;

function autoStartEngine() {
  if (engineAutoStart) return engineAutoStart;
  const statusEl = document.getElementById('headerStatus');
  const statusText = statusEl?.querySelector('.status-text');
  if (statusEl && statusText) {
    statusEl.style.display = 'flex';
    statusEl.className = 'header-status disconnected';
    statusText.textContent = (typeof szT === 'function' ? szT('starting_engine') : 'Starting engine...');
  }
  engineAutoStart = new Promise((resolve) => {
    try {
      chrome.runtime.sendMessage({ type: 'ENSURE_ENGINE' }, (reply) => {
        void chrome.runtime.lastError;
        resolve(reply || { ok: false, reason: 'no_reply' });
      });
    } catch (e) {
      resolve({ ok: false, reason: 'no_background' });
    }
  }).finally(() => { setTimeout(() => { engineAutoStart = null; }, 15000); });
  return engineAutoStart;
}

// Two different things used to arrive as one message with a URL in it:
// the engine is not running, and the engine is running but a yt-dlp call is
// slow. They need different words and different actions, and neither needs
// the request path.
const ENGINE_OFFLINE_CODE = 'ENGINE_OFFLINE';
const ENGINE_SLOW_CODE = 'ENGINE_SLOW';
const IS_WINDOWS_PLATFORM = /win/i.test(String(
  (typeof navigator !== 'undefined' && navigator.platform) || ''
));

// The launcher names differ by platform: START_SaveZone.cmd on Windows,
// ./run_engine.sh on Linux and macOS.
function engineOfflineActionText() {
  if (typeof szT === 'function') {
    return szT(IS_WINDOWS_PLATFORM ? 'engine_offline_action' : 'engine_offline_action_unix');
  }
  return IS_WINDOWS_PLATFORM
    ? "SaveZone's engine is not running. Start it with launchers/windows/START_SaveZone.cmd."
    : "SaveZone's engine is not running. Start it with ./run_engine.sh.";
}

function engineStartFailedText() {
  return szT(IS_WINDOWS_PLATFORM ? 'engine_start_failed' : 'engine_start_failed_unix');
}

function engineOfflineError(path) {
  const text = engineOfflineActionText();
  const error = new Error(text);
  error.name = 'EngineOfflineError';
  error.code = ENGINE_OFFLINE_CODE;
  error.debugPath = path; // logged, never shown
  return error;
}

function engineSlowError(path) {
  const text = (typeof szT === 'function')
    ? szT('engine_slow')
    : 'The engine is running but the site is taking too long to answer. Try again in a moment.';
  const error = new Error(text);
  error.name = 'EngineSlowError';
  error.code = ENGINE_SLOW_CODE;
  error.debugPath = path;
  return error;
}

// Ask the engine itself which of the two it is. A dead port fails in
// milliseconds, so this costs nothing when the engine is down.
async function engineAnswers() {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1500);
    const res = await fetch(`${API_BASE}/ping`, { signal: controller.signal });
    clearTimeout(timer);
    if (!res.ok) return false;
    const body = await res.json().catch(() => null);
    return !!(body && body.engine === 'savezone');
  } catch (e) {
    return false;
  }
}

// Anything a user can see goes through here, so no request path and no raw
// engine text ever reaches a panel.
function friendlyError(error) {
  if (!error) return '';
  if (error.code === ENGINE_OFFLINE_CODE) {
    return engineOfflineActionText();
  }
  if (error.code === ENGINE_SLOW_CODE) {
    return (typeof szT === 'function') ? szT('engine_slow') : String(error.message || '');
  }
  const raw = String(error.message || '');
  if (/^failed to fetch$|networkerror|load failed/i.test(raw)) {
    return (typeof szT === 'function') ? engineOfflineActionText() : raw;
  }
  return raw
    .replace(/https?:\/\/\S+/g, '')
    .replace(/\(\/[a-z0-9_\-\/?=&.%]+\)/gi, '')
    .trim();
}

function apiFetch(path, options = {}) {
  const timeoutMs = Number(options.timeoutMs) > 0 ? Number(options.timeoutMs) : API_DEFAULT_TIMEOUT_MS;
  const init = { ...options };
  delete init.timeoutMs;
  const headers = new Headers(init.headers || {});
  headers.set('X-SaveZone-Auth', API_AUTH_TOKEN);
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
  const clearTimer = () => clearTimeout(timer);
  const doFetch = () => fetch(`${API_BASE}${path}`, { ...init, headers, signal: init.signal || controller.signal });
  return doFetch()
    .catch(async (error) => {
      if (timedOut) {
        throw (await engineAnswers()) ? engineSlowError(path) : engineOfflineError(path);
      }
      if (isEngineUnreachableError(error)) {
        const started = await autoStartEngine();
        if (started && started.ok) return doFetch();
        throw engineOfflineError(path);
      }
      throw error;
    })
    .then((response) => {
      setEngineConnectivity(true);
      return response;
    })
    .catch((error) => {
      if (isEngineUnreachableError(error) || error.code === ENGINE_OFFLINE_CODE) {
        setEngineConnectivity(false, { notify: true });
      }
      throw error;
    })
    .finally(clearTimer);
}

// Read a JSON answer from the engine. A non-2xx status or a body that is not
// JSON used to reach the UI as an undefined value or an unhandled rejection;
// both now arrive as an Error with the engine's own detail attached.
async function apiJson(path, options = {}) {
  const response = await apiFetch(path, options);
  const text = await response.text().catch(() => '');
  if (!response.ok) {
    let detail = '';
    try {
      const parsed = JSON.parse(text);
      detail = typeof parsed.detail === 'string' ? parsed.detail : '';
    } catch (_) {
      detail = String(text || '').slice(0, 200);
    }
    const error = new Error(detail || `The engine answered with status ${response.status}`);
    error.status = response.status;
    error.body = text;
    throw error;
  }
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch (_) {
    const error = new Error('The engine sent an answer SaveZone could not read');
    error.status = response.status;
    error.body = text;
    throw error;
  }
}

// chrome.storage.local.set rejects when the profile is out of quota or the
// extension was reloaded; an unhandled rejection there is a console error the
// user sees and nothing else.
function savePrefs(items) {
  const report = (error) => {
    debugLog('[SaveZone] could not save settings', error);
    if (storageErrorReported) return;
    storageErrorReported = true;
    try { _console.warn('[SaveZone] Settings could not be saved:', (error && error.message) || error); } catch (_) {}
  };
  try {
    const pending = chrome.storage.local.set(items);
    if (pending && typeof pending.catch === 'function') pending.catch(report);
    return pending;
  } catch (error) {
    report(error);
    return Promise.resolve();
  }
}

function isEngineUnreachableError(error) {
  if (!error || error.name === 'AbortError') return false;
  if (error instanceof TypeError) return true;
  const msg = String(error.message || '').toLowerCase();
  return msg.includes('failed to fetch') || msg.includes('networkerror');
}

function setEngineConnectivity(isOnline, options = {}) {
  const notify = options.notify === true;
  const statusEl = document.getElementById('headerStatus');
  const statusText = statusEl?.querySelector('.status-text');
  const setupBtn = document.getElementById('setupGuideBtn');
  const manualAlert = document.getElementById('manualAlert');

  const offlineBar = document.getElementById('engineOfflineBar');
  if (isOnline) {
    if (statusEl) statusEl.style.display = 'none';
    if (setupBtn) setupBtn.style.display = 'none';
    if (offlineBar) offlineBar.style.display = 'none';
    return;
  }

  if (statusEl && statusText) {
    statusEl.style.display = 'flex';
    statusEl.className = 'header-status disconnected';
    statusText.textContent = (typeof szT === 'function' ? szT('engine_offline') : 'Engine offline');
  }

  if (manualAlert) manualAlert.style.display = 'none';
  if (setupBtn) setupBtn.style.display = 'flex';
  if (offlineBar) offlineBar.style.display = 'flex';

  if (notify) {
    const now = Date.now();
    if (now - lastEngineOfflineToastAt > ENGINE_OFFLINE_TOAST_COOLDOWN_MS) {
      showToast(szT('err_engine_start'), 'error', 4500);
      lastEngineOfflineToastAt = now;
    }
  }
}

// Engine failures that the popup says in the user's own words. A raw yt-dlp
// line, with its --flags and wiki links, never reaches the popup.
function translateEngineError(text) {
  if (!text) return '';
  switch (String(text)) {
    case 'SIGN_IN_REQUIRED': return szT('err_sign_in');
    case 'SESSION_EXPIRED': return szT('err_session_expired');
    case 'DRM_PROTECTED': return szT('err_drm');
    case 'AGE_RESTRICTED': return szT('err_age_restricted');
    case 'LIVE_STREAM': return szT('err_live_stream');
    case 'NO_MEDIA': return szT('err_no_media');
    case 'PRIVATE_PLAYLIST': return szT('err_private_playlist');
    case 'NO_FFMPEG': return szT('err_no_ffmpeg');
    case 'RATE_LIMITED': return szT('err_rate_limited');
    case 'PAGE_STALE': return szT('err_page_stale');
    case 'STREAM_NO_AUDIO_DOWNLOADER': return szT('err_stream_no_audio_downloader');
    case 'STREAM_NO_AUDIO_TRACK': return szT('err_stream_no_audio_track');
    case 'STREAM_NO_AUDIO': return szT('err_stream_no_audio');
    case 'INVALID_VIDEO_ID': return szT('err_bad_video_id');
    case 'STREAM_FAILED': return szT('err_unknown');
    case 'UNKNOWN_ERROR': return szT('err_unknown');
    case 'ADULT_BLOCKED': return szT('err_link_adult');
    default: return cleanEngineText(String(text));
  }
}

// Second line of defence: no "[extractor] id:" prefix, no URL, no --flag hint.
function cleanEngineText(text) {
  let out = String(text || '')
    .replace(/\x1b\[[0-9;]*m/g, '')
    .replace(/^ERROR:\s*/i, '')
    .replace(/^\[[^\]]+\]\s*[^\s:]*:\s*/, '')
    .replace(/See\s+https?:\/\/\S+.*$/i, '')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^[\s.\-]+|[\s.\-]+$/g, '');
  if (!out || /--[a-z][a-z-]+|traceback|yt_dlp|yt-dlp\./i.test(out)) {
    return szT('err_unknown');
  }
  return out.length > 160 ? out.slice(0, 160) + '...' : out;
}

// Ask the YouTube content script for the page's live URL. Bounded, because the
// popup must never wait on a tab that has no content script.
function awaitLivePageUrl(tabId) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      resolve(value || null);
    };
    szSendToTab({ id: tabId }, { type: 'GET_PAGE_URL' })
      .then((result) => finish(result && result.ok ? result.response && result.response.url : null))
      .catch(() => finish(null));
    setTimeout(() => finish(null), 700);
  });
}

function escapeHTML(str) {
  if (!str) return '';
  return str.replace(/[&<>"']/g, function(m) {
    return {
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;'
    }[m];
  });
}

function safeSend(msg) {
  try { chrome.runtime.sendMessage(msg); } catch (e) { /* context invalidated */ }
}

// ── One path for every message to a tab ──────────────────────────────────────
// chrome.tabs.sendMessage reports "Could not establish connection. Receiving
// end does not exist." whenever the content script is not in that tab, and an
// unread chrome.runtime.lastError turns into the red line he saw on popup.html.
// Every send goes through here: the error is always read, a page we should be
// active on gets the content script injected once and a retry, and a page we
// never inject into is never messaged at all.
const SZ_CONTENT_SCRIPTS = ['remote_audio.js', 'player_support.js', 'content.js'];
const szTabInjectionState = new Map(); // tabId -> 'injected' | 'failed' | 'unsupported'

function szTabIsInjectable(url) {
  const value = String(url || '');
  if (!/^https?:\/\//i.test(value)) return false;           // chrome://, about:, file:
  if (/^https?:\/\/(chromewebstore\.google\.com|chrome\.google\.com\/webstore)/i.test(value)) return false;
  return true;
}

async function szEnsureContentScript(tab) {
  if (!tab || tab.id == null || !szTabIsInjectable(tab.url)) {
    if (tab && tab.id != null) szTabInjectionState.set(tab.id, 'unsupported');
    return false;
  }
  if (szTabInjectionState.get(tab.id) === 'injected') return true;
  if (!chrome.scripting || !chrome.scripting.executeScript) return false;
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: SZ_CONTENT_SCRIPTS });
    szTabInjectionState.set(tab.id, 'injected');
    return true;
  } catch (e) {
    szTabInjectionState.set(tab.id, 'failed');
    return false;
  }
}

function szSendToTab(tab, message, { retryInjection = true } = {}) {
  return new Promise((resolve) => {
    if (!tab || tab.id == null) { resolve({ ok: false, reason: 'no_tab' }); return; }
    if (!szTabIsInjectable(tab.url)) { resolve({ ok: false, reason: 'unsupported_page' }); return; }
    let settled = false;
    let timer = null;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      resolve(value);
    };
    // A tab that never answers must not freeze the popup: the callback may
    // never come back at all when the content script is gone mid-call.
    timer = setTimeout(() => finish({ ok: false, reason: 'timeout' }), 3000);
    const deliver = (retryAllowed) => {
      try {
        const pending = chrome.tabs.sendMessage(tab.id, message, async (response) => {
          const err = chrome.runtime.lastError;  // read it, always
          if (!err) { szTabInjectionState.set(tab.id, 'injected'); finish({ ok: true, response }); return; }
          const missing = /Receiving end does not exist|Could not establish connection/i.test(err.message || '');
          if (retryAllowed && missing) {
            const injected = await szEnsureContentScript(tab);
            if (!injected) { finish({ ok: false, reason: 'no_receiver', error: err.message }); return; }
            deliver(false);
            return;
          }
          finish({ ok: false, reason: 'no_receiver', error: err.message });
        });
        // Chrome returns a promise as well as calling back; when the receiver
        // is gone it rejects, and an unhandled rejection is the same noise in
        // a different shape. The callback above already reports the failure.
        if (pending && typeof pending.catch === 'function') pending.catch(() => {});
      } catch (e) {
        finish({ ok: false, reason: 'send_failed', error: String((e && e.message) || e) });
      }
    };
    deliver(retryInjection);
  });
}

// Transport commands go to the playing tab, not the tab the popup happens to
// be open on: opened on another site there is no content script to talk to, and
// the background knows which tab is actually playing.
async function sendToPlayer(msg) {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab?.url?.includes('youtube.com')) {
    await szSendToTab(tab, msg);
    return;
  }
  chrome.runtime.sendMessage({ type: 'PLAYER_COMMAND', payload: msg }).catch(() => { });
}

async function sendToActiveTab(msg) {
  if (msg._skipTabCheck) {
    chrome.runtime.sendMessage(msg).catch(() => { });
    return;
  }
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab?.url?.includes('youtube.com')) {
    await szSendToTab(tab, msg);
  }
}

function extractVideoIdPopup(url) {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    if (!parsed.hostname.includes('youtube.com')) return null;
    const pathname = parsed.pathname;
    // /watch?v=VIDEO_ID
    if (pathname.startsWith('/watch')) {
      return parsed.searchParams.get('v');
    }
    // /shorts/, /v/, /embed/, /e/
    const match = pathname.match(/^\/(?:shorts|v|embed|e)\/([a-zA-Z0-9_-]{11})/);
    return match ? match[1] : null;
  } catch (e) {
    return null;
  }
}

function showRestrictionWarning() {
  const warning = document.getElementById('pageWarning');
  if (warning) {
    warning.style.display = 'flex';
    warning.classList.remove('pulse-warning');
    void warning.offsetWidth; // trigger reflow
    warning.classList.add('pulse-warning');
  }
}

function showToast(message, type = 'success', duration = 3000) {
  const container = document.getElementById('toastContainer');
  if (!container) return;

  const toast = document.createElement('div');
  const typeClass = type === 'success' ? 'toast-success' : (type === 'error' ? 'toast-error' : '');
  toast.className = `toast ${typeClass}`.trim();
  toast.textContent = message;
  container.appendChild(toast);

  requestAnimationFrame(() => {
    toast.classList.add('show');
  });

  setTimeout(() => {
    toast.classList.remove('show');
    setTimeout(() => toast.remove(), 400);
  }, duration);
  return toast;
}

// alert()/confirm()/prompt() are silently disabled in extension popups,
// so all confirmations go through this inline dialog instead.
function showConfirmDialog(message, confirmText = szT('confirm'), cancelText = szT('cancel')) {
  return new Promise((resolve) => {
    const dialog = document.getElementById('confirmDialog');
    const msgEl = document.getElementById('confirmMessage');
    const okBtn = document.getElementById('confirmOkBtn');
    const cancelBtn = document.getElementById('confirmCancelBtn');
    if (!dialog || !msgEl || !okBtn || !cancelBtn) { resolve(false); return; }

    msgEl.textContent = message;
    okBtn.textContent = confirmText;
    cancelBtn.textContent = cancelText;
    dialog.style.display = 'flex';

    const onOk = () => close(true);
    const onCancel = () => close(false);
    const close = (result) => {
      dialog.style.display = 'none';
      okBtn.removeEventListener('click', onOk);
      cancelBtn.removeEventListener('click', onCancel);
      resolve(result);
    };
    okBtn.addEventListener('click', onOk);
    cancelBtn.addEventListener('click', onCancel);
    okBtn.focus();
  });
}

// ── Stats ────────────────────────────────────────────────

function dateInRange(dateStr, range, todayStr, nowTime) {
  if (range.preset === 'all') return true;
  if (range.preset === 'custom') {
    if (range.start && dateStr < range.start) return false;
    if (range.end && dateStr > range.end) return false;
    return true;
  }
  const parts = dateStr.split('-');
  if (parts.length !== 3) return false;
  if (range.preset === 'month') {
    return dateStr.slice(0, 7) === todayStr.slice(0, 7);
  }
  if (range.preset === 'lastmonth') {
    const d = new Date(parseInt(todayStr.slice(0, 4), 10), parseInt(todayStr.slice(5, 7), 10) - 2, 1);
    const prev = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0');
    return dateStr.slice(0, 7) === prev;
  }
  const pastDate = new Date(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1, parseInt(parts[2], 10));
  const daysDiff = (nowTime - pastDate.getTime()) / (1000 * 3600 * 24);
  if (range.preset === 'today') return dateStr === todayStr;
  if (range.preset === 'yesterday') return daysDiff > 0 && daysDiff < 2 && dateStr !== todayStr;
  if (range.preset === '24h') return daysDiff < 2;
  if (range.preset === '7d') return daysDiff <= 7;
  if (range.preset === '14d') return daysDiff <= 14;
  if (range.preset === '30d') return daysDiff <= 30;
  return true;
}

function calculateFilteredStats(refBitrate) {
  let filteredBW = 0;
  let filteredDur = 0;
  let filteredUsed = 0;

  const todayStr = new Date().toISOString().split('T')[0];
  const nowTime = new Date().getTime();

  for (const dateStr in usageHistory) {
    if (!dateInRange(dateStr, currentRange, todayStr, nowTime)) continue;
    const dur = usageHistory[dateStr].duration || 0;
    const used = (usageHistory[dateStr].used || 0);
    const theoreticalVideoBytes = (refBitrate * 1000 / 8) * dur;
    filteredBW += Math.max(0, theoreticalVideoBytes - used);
    filteredDur += dur;
    filteredUsed += used;
  }
  displaySavedBytes = filteredBW;
  displayDuration = filteredDur;
  displayUsed = filteredUsed;
}

function getRefBitrate() {
  const el = document.getElementById('refResolution');
  return Math.max(0, parseInt(el?.value || '5000', 10)) || 5000;
}

// ── Formatters ───────────────────────────────────────────

function formatTime(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}h ${m}m ${s}s`;
  return `${m}m ${s}s`;
}

function formatBytes(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
  if (bytes < 1073741824) return (bytes / 1048576).toFixed(1) + ' MB';
  return (bytes / 1073741824).toFixed(2) + ' GB';
}

function formatTimeShort(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) {
    return `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
  }
  return `${m}:${s.toString().padStart(2, '0')}`;
}

// ── UI Updates ───────────────────────────────────────────

function updateTransportUI() {
  const playIcon = document.querySelector('.icon-play');
  const pauseIcon = document.querySelector('.icon-pause');
  if (playIcon) playIcon.style.display = isPlaying ? 'none' : 'block';
  if (pauseIcon) pauseIcon.style.display = isPlaying ? 'block' : 'none';
}

function audioLangDisplayName(code) {
  if (!code) return 'Original';
  try {
    const dn = new Intl.DisplayNames(['en'], { type: 'language' });
    return dn.of(String(code).replace('_', '-')) || code;
  } catch (e) {
    return code;
  }
}

function updateAudioLangUI() {
  const audioLangSelect = document.getElementById('audioLang');
  if (!audioLangSelect) return;
  const langs = (currentAudioInfo && currentAudioInfo.audioLanguages) || [];
  const fingerprint = langs.map(l => l.code || 'original').join('|');

  if (audioLangSelect.dataset.lastFingerprint !== fingerprint) {
    audioLangSelect.innerHTML = '';
    if (langs.length > 1) {
      langs.forEach(l => {
        const opt = document.createElement('option');
        opt.value = l.code || '';
        opt.textContent = audioLangDisplayName(l.code);
        audioLangSelect.appendChild(opt);
      });
      audioLangSelect.disabled = false;
      audioLangSelect.title = szT('audio_lang_current');
    } else {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = szT('original_only');
      audioLangSelect.appendChild(opt);
      audioLangSelect.disabled = true;
      audioLangSelect.title = szT('no_dubbed');
    }
    audioLangSelect.dataset.lastFingerprint = fingerprint;
  }

  const target = currentAudioLang || '';
  if (audioLangSelect.value !== target) {
    audioLangSelect.value = target;
  }
}

function updateQualityUI() {
  const qualitySelect = document.getElementById('audioQuality');
  if (!qualitySelect || !currentAudioInfo) return;

  if (currentAudioInfo.formats && currentAudioInfo.formats.length > 0) {
    const langs = currentAudioInfo.audioLanguages || [];
    let shownFormats = currentAudioInfo.formats;
    if (langs.length > 1) {
      const filtered = shownFormats.filter(f => (f.language || null) === (currentAudioLang || null));
      if (filtered.length > 0) shownFormats = filtered;
    }
    const formatFingerprint = shownFormats.map(f => f.format_id).join('|') + '@' + (currentAudioLang || '');

    if (qualitySelect.dataset.lastFingerprint !== formatFingerprint) {
      qualitySelect.innerHTML = '';
      shownFormats.forEach(f => {
        const opt = document.createElement('option');
        opt.value = f.format_id;

        const abr = Math.round(f.abr || 0);
        const ext = (f.ext || 'm4a').toUpperCase();
        let label = 'Standard';
        if (abr >= 150) label = 'Highest';
        else if (abr >= 120) label = 'High';
        else if (abr < 80) label = 'Data Saver';

        opt.text = `${label} (${abr} kbps • ${ext})`;
        qualitySelect.appendChild(opt);
      });
      qualitySelect.dataset.lastFingerprint = formatFingerprint;
    }

    if (qualitySelect.value !== currentAudioInfo.currentFormatId) {
      qualitySelect.value = currentAudioInfo.currentFormatId;
    }
  } else {
    qualitySelect.innerHTML = `<option value="">${szT('no_formats')}</option>`;
    qualitySelect.dataset.lastFingerprint = '';
  }
}

const RANGE_LABELS = {
  today: 'Today',
  yesterday: 'Yesterday',
  '24h': 'Last 24 Hours',
  '7d': 'Last 7 Days',
  '14d': 'Last 14 Days',
  '30d': 'Last 30 Days',
  month: 'This Month',
  lastmonth: 'Last Month',
  all: 'All time'
};

function rangeLabel(range) {
  if (range.preset === 'custom' && (range.start || range.end)) {
    const fmt = (s) => {
      const p = s.split('-');
      return `${parseInt(p[1], 10)}/${parseInt(p[2], 10)}`;
    };
    return `${range.start ? fmt(range.start) : '…'} - ${range.end ? fmt(range.end) : '…'}`;
  }
  return szT('range_' + range.preset) || RANGE_LABELS[range.preset] || szT('range_all');
}

function rangeSuffix(range) {
  if (range.preset === 'all') return szT('range_overall');
  return rangeLabel(range).toLowerCase();
}

function updateRangeUI() {
  const btnLabel = document.getElementById('rangeBtnLabel');
  if (btnLabel) btnLabel.textContent = rangeLabel(currentRange);
  document.querySelectorAll('#rangePresets button').forEach(b => {
    b.classList.toggle('active', b.dataset.preset === currentRange.preset);
  });
}

function setRange(range) {
  currentRange = range;
  savePrefs({
    rangePreset: range.preset,
    rangeStart: range.start || null,
    rangeEnd: range.end || null
  });
  updateRangeUI();
  calculateFilteredStats(getRefBitrate());
  updateUI();
}

function renderWeeklyChart() {
  const chart = document.getElementById('weeklyChart');
  const barsEl = document.getElementById('weeklyBars');
  const totalEl = document.getElementById('weeklyTotal');
  if (!chart || !barsEl) return;

  const dayLetters = ['S', 'M', 'T', 'W', 'T', 'F', 'S'];
  const days = [];
  let maxDur = 0;
  let totalDur = 0;

  for (let i = 6; i >= 0; i--) {
    const d = new Date(Date.now() - i * 24 * 3600 * 1000);
    const key = d.toISOString().split('T')[0];
    const entry = usageHistory[key] || { duration: 0, used: 0 };
    const dur = entry.duration || 0;
    const refBitrate = getRefBitrate();
    const saved = Math.max(0, (refBitrate * 1000 / 8) * dur - (entry.used || 0));
    days.push({ key, dur, saved, letter: dayLetters[d.getUTCDay()], isToday: i === 0 });
    if (dur > maxDur) maxDur = dur;
    totalDur += dur;
  }

  if (totalDur <= 0) {
    chart.style.display = 'none';
    return;
  }

  chart.style.display = 'block';
  if (totalEl) totalEl.textContent = formatTime(totalDur);

  barsEl.innerHTML = '';
  days.forEach(day => {
    const col = document.createElement('div');
    col.className = 'weekly-bar-col';
    const bar = document.createElement('div');
    bar.className = 'weekly-bar' + (day.isToday ? ' today' : '') + (day.dur <= 0 ? ' zero' : '');
    bar.style.height = (day.dur > 0 ? Math.max(6, Math.round((day.dur / maxDur) * 32)) : 2) + 'px';
    col.title = `${day.key}: ${formatTime(day.dur)} listened · ~${formatBytes(day.saved)} saved`;
    const label = document.createElement('div');
    label.className = 'weekly-bar-day';
    label.textContent = day.letter;
    col.appendChild(bar);
    col.appendChild(label);
    barsEl.appendChild(col);
  });
}

function updateStatsLabels() {
  const bandwidthValue = document.getElementById('bandwidthValue');
  const timeSavedValue = document.getElementById('timeSavedValue');
  const bandwidthUsedValue = document.getElementById('bandwidthUsedValue');

  if (bandwidthValue) bandwidthValue.textContent = formatBytes(displaySavedBytes);
  if (timeSavedValue) timeSavedValue.textContent = displayDuration >= 3600 ? `${Math.floor(displayDuration / 3600)}h ${Math.floor((displayDuration % 3600) / 60)}m` : formatTime(displayDuration);
  if (bandwidthUsedValue) bandwidthUsedValue.textContent = formatBytes(displayUsed);

  const labels = document.querySelectorAll('.stat-card .stat-label');
  if (labels[0]) labels[0].textContent = `${szT('bandwidth_saved')} (${rangeSuffix(currentRange)})`;
  if (labels[1]) labels[1].textContent = `${szT('time_listened')} (${rangeSuffix(currentRange)})`;

  renderWeeklyChart();
}

function updateUI() {
  const masterToggle = document.getElementById('masterToggle');
  const statusDot = document.querySelector('.status-dot');
  const nowPlaying = document.getElementById('nowPlaying');
  const trackTitle = document.getElementById('trackTitle');
  const trackArtist = document.getElementById('trackArtist');
  const togglePlayerBtn = document.getElementById('togglePlayerBtn');

  updateStatsLabels();

  if (masterToggle && !masterToggle.querySelector('input').checked) {
    statusDot.className = 'status-dot idle';
    if (nowPlaying) nowPlaying.style.display = 'none';
    if (togglePlayerBtn) togglePlayerBtn.style.display = 'none';
    return;
  }

  if (togglePlayerBtn) togglePlayerBtn.style.display = 'flex';

  if (currentAudioInfo) {
    statusDot.className = 'status-dot ' + (isPlaying ? 'playing' : 'ready');

    if (nowPlaying) nowPlaying.style.display = 'flex';

    if (trackTitle) trackTitle.textContent = currentAudioInfo.title;
    if (trackArtist) trackArtist.textContent = currentAudioInfo.artist || '';

    updateQualityUI();
    updateAudioLangUI();
    updateTransportUI();
    updateStatsLabels();
  } else {
    statusDot.className = 'status-dot idle';
    if (nowPlaying) nowPlaying.style.display = 'none';
  }
}

function setQuickPlaybackSpeedUI(speed) {
  const quickSpeed = document.getElementById('quickPlaybackSpeed');
  if (!quickSpeed) return;
  const nextValue = QUICK_SPEED_OPTIONS.includes(String(speed)) ? String(speed) : '1';
  quickSpeed.value = nextValue;
}

// ── DOM Ready ────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  // If the popup markup and this script ever drift apart, the popup must say
  // so instead of opening blank with an error only the console knows about.
  try {
  // UI language (English/Arabic): apply the saved choice, wire the header toggle.
  const langBtn = document.getElementById('langToggleBtn');
  const langLabel = document.getElementById('langToggleLabel');
  // The button shows the language a tap switches to: AR in the English popup,
  // EN in the Arabic one. Its accessible name says the same thing in words.
  const setLangLabel = (l) => {
    const marker = l === 'ar' ? 'EN' : 'AR';
    if (langLabel) langLabel.textContent = marker;
    if (langBtn) {
      const label = l === 'ar' ? 'التبديل إلى الإنجليزية (EN)' : 'Switch to Arabic (AR)';
      langBtn.setAttribute('aria-label', label);
      langBtn.title = label;
    }
  };
  chrome.storage.local.get('sz_ui_lang', (res) => {
    const lang = res && res.sz_ui_lang === 'ar' ? 'ar' : 'en';
    if (typeof szApplyLang === 'function') szApplyLang(lang);
    setLangLabel(lang);
  });
  langBtn?.addEventListener('click', () => {
    const next = (window.SZ_LANG === 'ar') ? 'en' : 'ar';
    savePrefs({ sz_ui_lang: next });
    if (typeof szApplyLang === 'function') szApplyLang(next);
    setLangLabel(next);
  });

  // Show the running engine's version in the footer (helps support:
  // "which engine are you on?").
  apiFetch('/ping')
    .then((r) => (r && r.ok ? r.json() : null))
    .then((data) => {
      const el = document.getElementById('engineVersionLabel');
      if (data && data.version) window._lastEngineVersion = String(data.version);
      if (data && data.installing) {
        // The engine is swapping the downloader right now and answers 503 to
        // everything that needs it; say so where the version is shown.
        const note = document.createElement('bdi');
        note.textContent = ' · ' + szT('engine_installing');
        note.style.color = '#c47f17';
        el && el.appendChild(note);
      }
      if (data && data.instance) window._lastEngineInstance = String(data.instance);
      if (data && typeof data.ffmpeg_ok === 'boolean') window._lastFfmpegOk = data.ffmpeg_ok;
      if (el && data && data.version) {
        // <bdi> keeps the Latin version run in order inside the Arabic line.
        el.textContent = szT('engine_word') + ' ';
        const bdi = document.createElement('bdi');
        bdi.textContent = String(data.version)
          + (data.ytdlp_version ? ' · yt-dlp ' + String(data.ytdlp_version) : '');
        // The version goes straight after the word "Engine"; the update note
        // and any warning follow it, so the line reads in that order.
        el.appendChild(bdi);
        const update = data.ytdlp_update || {};
        if (update.pending_install || update.pending_restart || data.restart_pending) {
          // The engine installs a newer downloader in the background; it only
          // takes effect in a new process. Nobody should have to find a CMD
          // window for that, so the note is a button: it asks the engine to
          // restart itself and the launcher brings it straight back.
          const restartBtn = document.createElement('button');
          restartBtn.id = 'engineRestartBtn';
          restartBtn.type = 'button';
          restartBtn.textContent = ' · ' + szT('engine_update_restart_btn');
          restartBtn.style.cssText = 'background:none;border:1px solid #2f7d32;color:#2f7d32;'
            + 'border-radius:6px;padding:1px 6px;font-size:9px;cursor:pointer;margin-inline-start:4px;';
          restartBtn.addEventListener('click', () => restartEngine(restartBtn));
          if (data.supervised === false) {
            // Without a launcher a restart is a shutdown: say so instead of
            // offering a button that cannot work.
            restartBtn.disabled = true;
            restartBtn.style.borderColor = 'var(--text-muted)';
            restartBtn.style.color = 'var(--text-muted)';
            restartBtn.style.cursor = 'default';
            restartBtn.title = szT('engine_no_supervisor');
          } else {
            restartBtn.title = szT('engine_restart_warning');
          }
          el.appendChild(restartBtn);
        } else if (data.ytdlp_stale) {
          // The downloader behind the engine is what YouTube breaks first, and
          // an old one fails silently. Say it where the version is shown.
          const warn = document.createElement('bdi');
          warn.textContent = ' · ' + szT('engine_outdated');
          warn.style.color = '#c47f17';
          warn.title = data.ytdlp_age_days
            ? 'yt-dlp is ' + data.ytdlp_age_days + ' days old — run launchers/windows/START_SaveZone.cmd to update it'
            : 'yt-dlp is old — run launchers/windows/START_SaveZone.cmd to update it';
          el.appendChild(warn);
        }
      }
    })
    .catch(() => { });

  // Ask the engine to restart itself, then wait for the new process to answer.
  // The engine finishes any download first, so this can take a while: say so
  // instead of leaving a dead-looking footer.
  async function restartEngine(button) {
    const before = window._lastEngineInstance || '';
    button.disabled = true;
    button.textContent = ' · ' + szT('engine_restarting');
    button.style.borderColor = 'var(--text-muted)';
    button.style.color = 'var(--text-muted)';
    try {
      await apiFetch('/engine/restart', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: 'from the footer button' })
      });
    } catch (e) {
      debugLog(e);
    }
    const deadline = Date.now() + 120000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1000));
      try {
        const res = await apiFetch('/ping');
        if (!res || !res.ok) continue;
        const ping = await res.json();
        const update = ping.ytdlp_update || {};
        const instance = String(ping.instance || '');
        const changed = instance && before && instance !== before;
        // A new engine installs the recorded release before it serves anything,
        // so wait for that window to close as well: "done" must mean usable.
        if (changed && !update.pending_restart && !ping.restart_pending && !ping.installing) {
          window._lastEngineInstance = instance;
          button.textContent = ' · ' + szT('engine_restart_done');
          button.style.borderColor = 'var(--accent-success)';
          button.style.color = 'var(--accent-success)';
          setTimeout(() => { button.remove(); }, 4000);
          return;
        }
      } catch (e) { /* the engine is down while it restarts */ }
    }
    button.disabled = false;
    button.textContent = ' · ' + szT('engine_restart_btn');
  }

  // ── Theme Toggle ─────────────────────────────────────────────────────────
  const themeToggleBtn = document.getElementById('themeToggleBtn');
  const themeIconMoon = document.getElementById('themeIconMoon');
  const themeIconSun = document.getElementById('themeIconSun');

  const applyTheme = (isLight) => {
    document.body.classList.toggle('light-mode', isLight);
    if (themeIconMoon) themeIconMoon.style.display = isLight ? 'none' : 'block';
    if (themeIconSun) themeIconSun.style.display = isLight ? 'block' : 'none';
  };

  // Restore saved preference
  chrome.storage.local.get('yt_theme', (result) => {
    applyTheme(result.yt_theme !== 'dark');
  });



  if (themeToggleBtn) {
    themeToggleBtn.addEventListener('click', () => {
      const isLight = document.body.classList.contains('light-mode');
      applyTheme(!isLight);
      savePrefs({ yt_theme: !isLight ? 'light' : 'dark' });
    });
  }



  const playPauseBtn = document.getElementById('playPauseBtn');
  const togglePlayerBtn = document.getElementById('togglePlayerBtn');
  const masterToggle = document.getElementById('masterToggle');
  const audioQuality = document.getElementById('audioQuality');
  const playbackSpeed = document.getElementById('playbackSpeed');
  const quickPlaybackSpeed = document.getElementById('quickPlaybackSpeed');
  const resetStatsBtn = document.getElementById('resetStatsBtn');
  const statsBtn = document.getElementById('statsBtn');
  const statsPanel = document.getElementById('statsPanel');
  const closeStatsBtn = document.getElementById('closeStatsBtn');
  const openSettingsBtn = document.getElementById('openSettingsBtn');
  const settingsPanel = document.getElementById('settingsPanel');
  const closeSettingsBtn = document.getElementById('closeSettingsBtn');
  const refResolution = document.getElementById('refResolution');
  const progressBar = document.getElementById('progressBar');
  const progressFill = document.getElementById('progressFill');
  const progressThumb = document.getElementById('progressThumb');
  const timeCurrent = document.getElementById('timeCurrent');
  const timeTotal = document.getElementById('timeTotal');
  const rewindBtn = document.getElementById('rewindBtn');
  const forwardBtn = document.getElementById('forwardBtn');
  const popupVolume = document.getElementById('popupVolume');
  const muteBtn = document.getElementById('muteBtn');
  const volumeOnIcon = document.querySelector('.volume-on-icon');
  const volumeOffIcon = document.querySelector('.volume-off-icon');
  const overlayStyle = document.getElementById('overlayStyle');
  let hasAuthoritativePopupVolume = false;

  const applyPopupVolumeState = (rawVolume) => {
    const vol = Math.max(0, Math.min(100, Math.round(Number(rawVolume) || 0)));
    if (popupVolume) {
      popupVolume.value = vol;
      popupVolume.style.setProperty('--vol-percent', vol + '%');
    }
    previousVolume = vol;
    isMuted = vol === 0;
    if (volumeOnIcon) volumeOnIcon.style.display = isMuted ? 'none' : 'block';
    if (volumeOffIcon) volumeOffIcon.style.display = isMuted ? 'block' : 'none';
  };

  // Load saved state
  chrome.tabs.query({ active: true, currentWindow: true }, async (tabs) => {
    const activeTab = tabs[0];
    let videoId = extractVideoIdPopup(activeTab?.url);

    // Playlist pages (youtube.com/playlist?list=...) have no video id but
    // still support the full-playlist download — they are not restricted.
    let isPlaylistPage = false;
    try {
      const u = new URL(activeTab?.url || 'about:blank');
      isPlaylistPage = !videoId && !!u.searchParams.get('list');
    } catch (e) { }

    // YouTube changes the address without reloading, so the tab URL can lag a
    // navigation and a playlist page can look like a page with nothing on it.
    if (!videoId && !isPlaylistPage && /youtube\.com/i.test(activeTab?.url || '')) {
      try {
        const live = awaitLivePageUrl(activeTab.id);
        if (live) {
          const liveId = extractVideoIdPopup(live);
          if (liveId) {
            videoId = liveId;
          } else if (new URL(live).searchParams.get('list')) {
            isPlaylistPage = true;
          }
        }
      } catch (e) { }
    }

    if (!videoId && !isPlaylistPage) {
      isRestricted = true;
      const warning = document.getElementById('pageWarning');
      if (warning) warning.style.display = 'flex';

      // Gray out restricted elements visually
      if (masterToggle) masterToggle.style.opacity = '0.5';
      const dBtn = document.getElementById('downloadBtn');
      if (dBtn) dBtn.style.opacity = '0.5';
    }

    chrome.storage.local.get(['extensionEnabled', 'refResValue', 'userVolume', 'preferredSpeed', 'preferredFormatId', 'preferredAudioLang', 'overlayStyle', 'rangePreset', 'rangeStart', 'rangeEnd'], (result) => {
      if (result.preferredFormatId) {
        audioQuality.value = result.preferredFormatId;
      }
      currentAudioLang = result.preferredAudioLang || null;
      if (result.refResValue) {
        refResolution.value = result.refResValue;
      }

      // Keep the Audio Language and Quality selectors in sync when the
      // language is changed elsewhere (floating player, another tab).
      chrome.storage.onChanged.addListener((changes, area) => {
        if (area !== 'local' || !changes.preferredAudioLang) return;
        currentAudioLang = changes.preferredAudioLang.newValue || null;
        updateAudioLangUI();
        updateQualityUI();
      });

      if (result.rangePreset) {
        currentRange = {
          preset: result.rangePreset,
          start: result.rangeStart || null,
          end: result.rangeEnd || null
        };
        if (rangeStart && result.rangeStart) rangeStart.value = result.rangeStart;
        if (rangeEnd && result.rangeEnd) rangeEnd.value = result.rangeEnd;
        updateRangeUI();
      }
      calculateFilteredStats(getRefBitrate());
      updateStatsLabels();

      if (result.preferredSpeed) {
        if (playbackSpeed) playbackSpeed.value = result.preferredSpeed;
      }
      setQuickPlaybackSpeedUI(result.preferredSpeed || '1');

      if (result.overlayStyle && overlayStyle) {
        overlayStyle.value = result.overlayStyle;
      }

      if (result.userVolume !== undefined && !hasAuthoritativePopupVolume) {
        applyPopupVolumeState(result.userVolume);
      }

      const toggleInput = masterToggle.querySelector('input');
      // Default to global setting before we hear back from the tab
      toggleInput.checked = result.extensionEnabled === true;

      // Also set the global toggle in settings
      const globalToggleInput = document.getElementById('globalToggle')?.querySelector('input');
      if (globalToggleInput) globalToggleInput.checked = result.extensionEnabled === true;

      updateUI();
    });
  });

  // Audio Language (dubbed audio tracks of the current video)
  const audioLangSelect = document.getElementById('audioLang');
  if (audioLangSelect) {
    audioLangSelect.addEventListener('change', () => {
      currentAudioLang = audioLangSelect.value || null;
      savePrefs({ preferredAudioLang: currentAudioLang });
      chrome.storage.local.remove('preferredFormatId');
      sendToActiveTab({ type: 'SET_AUDIO_LANG', lang: currentAudioLang });
    });
  }

  // Audio Quality
  audioQuality.addEventListener('change', () => {
    savePrefs({ preferredFormatId: audioQuality.value });
    sendToActiveTab({ type: 'CHANGE_FORMAT', formatId: audioQuality.value });
  });

  // Playback Speed
  playbackSpeed?.addEventListener('change', () => {
    const val = playbackSpeed.value;
    savePrefs({ preferredSpeed: val });
  });

  quickPlaybackSpeed?.addEventListener('change', () => {
    const val = quickPlaybackSpeed.value;
    setQuickPlaybackSpeedUI(val);
    sendToPlayer({ type: 'SET_SPEED', speed: parseFloat(val) });
  });

  // Overlay Style
  overlayStyle?.addEventListener('change', () => {
    const val = overlayStyle.value;
    savePrefs({ overlayStyle: val });
    sendToActiveTab({ type: 'SET_OVERLAY_STYLE', style: val });
  });

  // Mute / Unmute
  if (muteBtn) {
    muteBtn.addEventListener('click', () => {
      isMuted = !isMuted;
      const vol = isMuted ? 0 : previousVolume;

      if (volumeOnIcon) volumeOnIcon.style.display = isMuted ? 'none' : 'block';
      if (volumeOffIcon) volumeOffIcon.style.display = isMuted ? 'block' : 'none';
      if (popupVolume) {
        popupVolume.value = vol;
        popupVolume.style.setProperty('--vol-percent', vol + '%');
      }

      savePrefs({ userVolume: vol });
      sendToPlayer({ type: 'VOLUME', volume: vol / 100 });
    });
  }

  // Volume control
  popupVolume?.addEventListener('input', () => {
    const val = parseInt(popupVolume.value);
    popupVolume.style.setProperty('--vol-percent', val + '%');

    if (val > 0) {
      isMuted = false;
      previousVolume = val;
      if (volumeOnIcon) volumeOnIcon.style.display = 'block';
      if (volumeOffIcon) volumeOffIcon.style.display = 'none';
    }

    savePrefs({ userVolume: val });
    sendToPlayer({ type: 'VOLUME', volume: val / 100 });
  });

  // Master toggle (Per-Tab Enable/Disable)
  masterToggle.addEventListener('click', (e) => {
    if (!isRestricted) return;
    e.preventDefault();
    e.stopPropagation();
    const input = masterToggle.querySelector('input');
    if (input) {
      input.checked = false;
    }
    showRestrictionWarning();
  });

  const masterToggleInput = masterToggle?.querySelector('input');
  masterToggleInput?.addEventListener('change', () => {
    if (isRestricted) {
      masterToggleInput.checked = false;
      showRestrictionWarning();
      return;
    }
    const isEnabled = masterToggleInput.checked;
    debugLog('[POPUP] Toggle extension (TAB-SPECIFIC):', isEnabled);
    // Route through native in-page toggle path for exact behavior parity.
    sendToActiveTab({ type: 'TOGGLE_FROM_POPUP', enabled: isEnabled });
    updateUI();
  });

  // Global Toggle (Settings Panel)
  const globalToggle = document.getElementById('globalToggle');
  if (globalToggle) {
    globalToggle.addEventListener('click', (e) => e.stopPropagation());
    const globalInput = globalToggle.querySelector('input');
    globalInput?.addEventListener('change', () => {
      const isEnabled = globalInput.checked;
      debugLog('[POPUP] Toggle extension (GLOBAL):', isEnabled);
      // Global toggle updates the default for future tabs only.
      // It should not force-change currently open tabs.
      savePrefs({ extensionEnabled: isEnabled });
    });
  }

  // Play/pause
  playPauseBtn.addEventListener('click', () => {
    sendToPlayer({ type: isPlaying ? 'PAUSE' : 'PLAY' });
  });

  // Rewind / forward
  rewindBtn?.addEventListener('click', () => {
    sendToPlayer({ type: 'SKIP', delta: -10 });
  });

  forwardBtn?.addEventListener('click', () => {
    sendToPlayer({ type: 'SKIP', delta: 10 });
  });

  // Progress bar seeking
  progressBar?.addEventListener('click', (e) => {
    if (!currentAudioInfo) return;
    const rect = progressBar.getBoundingClientRect();
    const pos = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    sendToPlayer({ type: 'SEEK', position: pos });
  });

  // Toggle player
  togglePlayerBtn.addEventListener('click', () => {
    sendToPlayer({ type: 'TOGGLE_PLAYER' });
    const span = togglePlayerBtn.querySelector('span');
    if (span) {
      span.textContent = span.textContent === 'Show Player' ? 'Hide Player' : 'Show Player';
    }
  });

  // Stats toggle
  if (statsBtn && statsPanel) {
    statsBtn.addEventListener('click', () => {
      const isVisible = statsPanel.style.display === 'block';
      statsPanel.style.display = isVisible ? 'none' : 'block';
      if (settingsPanel) settingsPanel.style.display = 'none';
      const downloadPanel = document.getElementById('downloadPanel');
      if (downloadPanel) downloadPanel.style.display = 'none';
      if (!isVisible) {
        chrome.storage.local.get(['usageHistory'], (result) => {
          usageHistory = result.usageHistory || {};
          calculateFilteredStats(getRefBitrate());
          updateUI();
        });
      }
    });
  }

  if (closeStatsBtn && statsPanel) {
    closeStatsBtn.addEventListener('click', () => {
      statsPanel.style.display = 'none';
    });
  }

  // Settings panel toggle
  if (openSettingsBtn && settingsPanel) {
    openSettingsBtn.addEventListener('click', () => {
      const isVisible = settingsPanel.style.display === 'block';
      settingsPanel.style.display = isVisible ? 'none' : 'block';
      if (statsPanel) statsPanel.style.display = 'none';
      const downloadPanel = document.getElementById('downloadPanel');
      if (downloadPanel) downloadPanel.style.display = 'none';
    });
  }

  // A shortcut asks for the settings panel; the flag is consumed once so a
  // later ordinary open does not jump there again.
  (async () => {
    let requested = false;
    try {
      const got = await chrome.storage.local.get('sz_open_settings');
      requested = !!(got && got.sz_open_settings);
      if (requested) await chrome.storage.local.remove('sz_open_settings');
    } catch (e) { requested = false; }
    if (!requested && !/[?&]open=settings\b/.test(location.search)) return;
    if (openSettingsBtn) openSettingsBtn.click();
  })();

  if (closeSettingsBtn && settingsPanel) {
    closeSettingsBtn.addEventListener('click', () => {
      settingsPanel.style.display = 'none';
    });
  }

  // Reset stats
  if (resetStatsBtn) {
    resetStatsBtn.addEventListener('click', async () => {
      const ok = await showConfirmDialog(szT('delete_history_q'), szT('delete_word'));
      if (ok) {
        chrome.storage.local.remove('usageHistory', () => {
          usageHistory = {};
          calculateFilteredStats(getRefBitrate());
          updateUI();
        });
      }
    });
  }

  // Clear all settings
  const clearAllSettingsBtn = document.getElementById('clearAllSettingsBtn');
  if (clearAllSettingsBtn) {
    clearAllSettingsBtn.addEventListener('click', async () => {
      const ok = await showConfirmDialog(szT('reset_settings_q'), szT('reset_word'));
      if (ok) {
        chrome.storage.local.clear(() => {
          showToast(szT('settings_cleared'));
          setTimeout(() => window.location.reload(), 800);
        });
      }
    });
  }

  // Save path button + inline editor (prompt() is disabled in extension popups)
  const changeSavePathBtn = document.getElementById('changeSavePathBtn');
  const savePathDisplay = document.getElementById('savePathDisplay');
  const savePathEditorRow = document.getElementById('savePathEditorRow');
  const savePathInput = document.getElementById('savePathInput');
  const savePathSaveBtn = document.getElementById('savePathSaveBtn');
  const savePathCancelBtn = document.getElementById('savePathCancelBtn');
  let currentSavePath = '';

  if (changeSavePathBtn) {
    apiFetch('/settings/save_path')
      .then(r => r.json())
      .then(data => {
        if (data.save_path) {
          currentSavePath = data.save_path;
          if (savePathDisplay) {
            const shortPath = data.save_path.split(/[\\/]/).filter(Boolean).slice(-2).join('/');
            savePathDisplay.textContent = shortPath;
          }
        }
      })
      .catch(() => {
        // Server not running - ignore
      });

    const hideEditor = () => {
      if (savePathEditorRow) savePathEditorRow.style.display = 'none';
    };

    const saveNewPath = async () => {
      let cleanedPath = (savePathInput?.value || '').trim();
      if (!cleanedPath) {
        showToast(szT('enter_folder'), 'error');
        return;
      }
      cleanedPath = cleanedPath.replace(/^["']|["']$/g, '');
      cleanedPath = cleanedPath.replace(/\\/g, '/');

      try {
        const res = await apiFetch('/settings/save_path', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: cleanedPath })
        });
        const data = await res.json();
        if (data.status === 'ok') {
          currentSavePath = data.save_path || cleanedPath;
          if (savePathDisplay) {
            savePathDisplay.textContent = currentSavePath.split(/[\\/]/).filter(Boolean).slice(-2).join('/');
          }
          hideEditor();
          showToast(szT('downloads_save_to').replace('{path}', currentSavePath));
        } else {
          showToast(szT('invalid_path') + ': ' + (data.message || szT('unknown_error')), 'error', 4500);
        }
      } catch (err) {
        debugLog(err);
        showToast(szT('engine_unreachable'), 'error', 4500);
      }
    };

    const showTypedEditor = () => {
      if (!savePathEditorRow || !savePathInput) return;
      savePathEditorRow.style.display = 'flex';
      savePathInput.value = currentSavePath || '';
      savePathInput.focus();
      savePathInput.select();
    };

    let picking = false;
    changeSavePathBtn.addEventListener('click', async () => {
      if (picking) return;
      picking = true;
      changeSavePathBtn.disabled = true;
      const pendingToast = showToast(szT('choose_folder'), 'success', 60000);
      try {
        const res = await apiFetch('/settings/pick_folder', { method: 'POST' });
        const data = await res.json();
        if (pendingToast) pendingToast.remove();
        if (data.status === 'ok') {
          currentSavePath = data.save_path;
          if (savePathDisplay) {
            savePathDisplay.textContent = currentSavePath.split(/[\\/]/).filter(Boolean).slice(-2).join('/');
          }
          hideEditor();
          showToast(szT('downloads_save_to').replace('{path}', currentSavePath));
        } else if (data.status === 'cancelled') {
          showToast(szT('no_folder_chosen'));
        } else if (data.status === 'busy') {
          showToast(szT('folder_window_open'), 'error', 4000);
        } else {
          showToast(szT('folder_window_unavail'), 'error', 4500);
          showTypedEditor();
        }
      } catch (err) {
        debugLog(err);
        if (pendingToast) pendingToast.remove();
        showToast(szT('engine_unreachable'), 'error', 4500);
      } finally {
        picking = false;
        changeSavePathBtn.disabled = false;
      }
    });

    document.getElementById('typeSavePathBtn')?.addEventListener('click', () => {
      if (!savePathEditorRow) return;
      if (savePathEditorRow.style.display === 'none') showTypedEditor();
      else hideEditor();
    });

    savePathSaveBtn?.addEventListener('click', saveNewPath);
    savePathCancelBtn?.addEventListener('click', hideEditor);
    savePathInput?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') saveNewPath();
      if (e.key === 'Escape') hideEditor();
    });
  }

  // Subtitle settings (stored by the engine so downloads use them too)
  (function wireSubtitleSettings() {
    const toggle = document.getElementById('subsToggle');
    const langs = document.getElementById('subsLangsInput');
    if (!toggle || !langs) return;
    const input = toggle.querySelector('input');
    toggle.addEventListener('click', (e) => e.stopPropagation());
    apiFetch('/settings/subtitles').then((r) => r.json()).then((d) => {
      if (typeof d.enabled === 'boolean') input.checked = d.enabled;
      if (d.langs) langs.value = d.langs;
    }).catch(() => {});
    const save = async (body, revert) => {
      try {
        const res = await apiFetch('/settings/subtitles', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
        });
        const data = await res.json();
        if (!res.ok) throw new Error(translateEngineError(data.detail) || szT('session_failed'));
        if (data.langs) langs.value = data.langs;
        showToast(body.enabled !== undefined
          ? (data.enabled ? 'Subtitles will be saved with downloads' : 'Subtitles off for downloads')
          : `Subtitle languages: ${data.langs}`);
      } catch (e) {
        if (revert) revert();
        showToast(friendlyError(e) || engineOfflineActionText(), 'error', 4500);
      }
    };
    input.addEventListener('change', () => save({ enabled: input.checked }, () => { input.checked = !input.checked; }));
    langs.addEventListener('change', () => save({ langs: langs.value }, () => {
      apiFetch('/settings/subtitles').then((r) => r.json()).then((d) => { if (d.langs) langs.value = d.langs; }).catch(() => {});
    }));
  })();

  // Reading cookies for a site needs host permission for that site. YouTube
  // is already granted in the manifest; anything else is asked for at the
  // moment the download is clicked, for that one host, and only then.
  async function ensureSitePermission(host) {
    const clean = String(host || '').replace(/^www\./, '').toLowerCase();
    if (!clean) return false;
    if (/(^|\.)youtube\.com$|(^|\.)youtu\.be$/.test(clean)) return true;
    if (!chrome.permissions || !chrome.permissions.request) return false;
    const origin = `https://${clean}/*`;
    try {
      if (await chrome.permissions.contains({ origins: [origin] })) return true;
      return await chrome.permissions.request({ origins: [origin] });
    } catch (e) {
      debugLog('[SaveZone] permission request failed:', e);
      return false;
    }
  }

  // The cookies only need refreshing once they are older than the engine's own
  // limit, so opening the popup ten times does not mean ten cookie reads.
  async function sessionNeedsRefresh() {
    try {
      const res = await apiFetch('/settings/session-cookies', { timeoutMs: 4000 });
      const data = await res.json();
      return !data.session || data.session_stale === true;
    } catch (e) {
      return true;
    }
  }

  // ---- Use my browser session (cookies without any manual export) ----
  // chrome.cookies answers this extension directly, so nothing reads the
  // browser's encrypted database and no file has to be exported.
  async function syncBrowserSession(site = 'youtube.com', { quiet = false } = {}) {
    const status = document.getElementById('sessionStatus');
    const signinBtn = document.getElementById('sessionSigninBtn');
    if (status) status.textContent = szT('session_working');
    if (signinBtn) signinBtn.style.display = 'none';
    try {
      if (!chrome.cookies || !chrome.cookies.getAll) throw new Error(szT('session_unavailable'));
      const cookies = await savezoneCollectSessionCookies(chrome.cookies, site);
      if (!cookies.length) {
        if (status) status.textContent = szT('session_none').replace('{site}', site);
        if (signinBtn) signinBtn.style.display = '';
        if (!quiet) showToast(szT('session_none').replace('{site}', site), 'error', 5000);
        return { ok: false, signed_in: false };
      }
      const res = await apiFetch('/settings/session-cookies', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ site, cookies }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(translateEngineError(data.detail) || szT('session_failed'));
      const signedIn = !!data.signed_in;
      const siteLabel = data.site || site;
      // The sign-in button opens YouTube's sign-in page, so it only belongs
      // next to a YouTube session.
      const isYouTubeSite = /(^|\.)youtube\.com$|(^|\.)youtu\.be$/.test(String(siteLabel).toLowerCase());
      if (status) {
        status.textContent = signedIn
          ? szT('session_ok').replace('{n}', data.saved).replace('{site}', siteLabel)
          : szT('session_anonymous').replace('{n}', data.saved).replace('{site}', siteLabel);
      }
      if (!signedIn) {
        if (signinBtn) signinBtn.style.display = isYouTubeSite ? '' : 'none';
        if (!quiet) {
          showToast(
            szT('session_anonymous').replace('{n}', data.saved).replace('{site}', siteLabel),
            'error', 6000
          );
        }
      } else if (!quiet) {
        showToast(szT('session_ok').replace('{n}', data.saved).replace('{site}', siteLabel), 'success', 4000);
      }
      savePrefs({ sessionSyncEnabled: true });
      return { ok: true, signed_in: signedIn, saved: data.saved };
    } catch (e) {
      if (status) status.textContent = friendlyError(e) || szT('session_failed');
      if (!quiet) showToast(friendlyError(e) || szT('session_failed'), 'error', 5000);
      return { ok: false, signed_in: false };
    }
  }

  // What the engine actually holds, and for which site. The panel says the
  // site, so a session saved for one site never reads as a YouTube sign-in.
  async function refreshSessionStatus() {
    const status = document.getElementById('sessionStatus');
    if (!status) return;
    try {
      const res = await apiFetch('/settings/session-cookies', { timeoutMs: 4000 });
      const data = await res.json();
      if (!data.session) return;
      const sites = (data.session_sites || []).map((entry) => entry.site).filter(Boolean);
      const total = (data.session_sites || []).reduce((sum, entry) => sum + (entry.cookies || 0), 0);
      const label = sites.length ? sites.join(', ') : (data.session_site || '');
      if (!label) return;
      const signinBtn = document.getElementById('sessionSigninBtn');
      if (signinBtn) {
        const hasYouTube = sites.some((s) => /(^|\.)youtube\.com$/.test(s));
        signinBtn.style.display = hasYouTube ? '' : 'none';
      }
      status.textContent = szT('session_in_use')
        .replace('{n}', total || data.session_count || 0)
        .replace('{site}', label);
    } catch (e) { /* engine offline: the hint stays as it is */ }
  }

  // The engine-offline bar. "Start the engine" asks the native host to run
  // START_SaveZone.cmd; if that is not installed, the setup guide says where
  // the script lives instead of leaving him to guess.
  const engineStartBtn = document.getElementById('engineStartBtn');
  const engineSetupLink = document.getElementById('engineSetupLink');
  const engineOfflineText = document.getElementById('engineOfflineText');

  function showEngineStartFailure() {
    if (engineOfflineText) engineOfflineText.textContent = engineStartFailedText();
    const guide = document.getElementById('setupGuide');
    if (guide) guide.style.display = 'block';
  }

  engineStartBtn?.addEventListener('click', async () => {
    if (engineStartBtn.dataset.busy === '1') return;
    engineStartBtn.dataset.busy = '1';
    if (engineOfflineText) engineOfflineText.textContent = szT('starting_engine');
    try {
      chrome.runtime.sendMessage({ type: 'ENSURE_ENGINE' }, async (reply) => {
        void chrome.runtime.lastError;
        engineStartBtn.dataset.busy = '0';
        if (reply && reply.ok) {
          setEngineConnectivity(true);
          window.location.reload();
          return;
        }
        showEngineStartFailure();
      });
    } catch (e) {
      engineStartBtn.dataset.busy = '0';
      showEngineStartFailure();
    }
  });

  engineSetupLink?.addEventListener('click', () => {
    const guide = document.getElementById('setupGuide');
    if (guide) guide.style.display = guide.style.display === 'block' ? 'none' : 'block';
  });

  document.getElementById('sessionBtn')?.addEventListener('click', () => syncBrowserSession());
  document.getElementById('sessionSigninBtn')?.addEventListener('click', () => {
    chrome.tabs.create({ url: 'https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F' });
  });
  document.getElementById('sessionOffBtn')?.addEventListener('click', async () => {
    try { await apiFetch('/settings/session-cookies/clear', { method: 'POST' }); } catch (e) { }
    savePrefs({ sessionSyncEnabled: false });
    const status = document.getElementById('sessionStatus');
    if (status) status.textContent = szT('session_off');
    const signinBtn = document.getElementById('sessionSigninBtn');
    if (signinBtn) signinBtn.style.display = 'none';
    showToast(szT('session_off'), 'success', 3000);
  });

  // A stale cookie is the difference between a working download and a bot
  // check, so refresh quietly on every popup open once he has turned it on.
  chrome.storage.local.get(['sessionSyncEnabled'], async (prefs) => {
    refreshSessionStatus();
    if (!prefs || !prefs.sessionSyncEnabled) return;
    if (await sessionNeedsRefresh()) syncBrowserSession('youtube.com', { quiet: true });
  });

  // Reference resolution
  refResolution.addEventListener('change', () => {
    savePrefs({ refResValue: refResolution.value });
    calculateFilteredStats(getRefBitrate());
    updateUI();
  });

  // Time Range picker (shared by both stat cards)
  const rangePicker = document.getElementById('rangePicker');
  const rangeBtn = document.getElementById('rangeBtn');
  const rangePanel = document.getElementById('rangePanel');
  const rangeStart = document.getElementById('rangeStart');
  const rangeEnd = document.getElementById('rangeEnd');
  const rangeApply = document.getElementById('rangeApply');

  if (rangeBtn && rangePanel) {
    rangeBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      rangePanel.style.display = rangePanel.style.display === 'none' ? 'block' : 'none';
    });
    rangePanel.addEventListener('click', (e) => e.stopPropagation());
    document.addEventListener('click', () => {
      if (rangePanel.style.display !== 'none') rangePanel.style.display = 'none';
    });
  }

  document.querySelectorAll('#rangePresets button').forEach(btn => {
    btn.addEventListener('click', () => {
      setRange({ preset: btn.dataset.preset, start: rangeStart?.value || null, end: rangeEnd?.value || null });
    });
  });

  if (rangeApply) {
    rangeApply.addEventListener('click', () => {
      if (!rangeStart?.value && !rangeEnd?.value) return;
      setRange({ preset: 'custom', start: rangeStart.value || null, end: rangeEnd.value || null });
      if (rangePanel) rangePanel.style.display = 'none';
    });
  }

  // Message listener from background/content
  chrome.runtime.onMessage.addListener((message, sender) => {
    // For progress updates, only accept if we have matching video or no current video
    if (message.type === 'PROGRESS_UPDATED') {
      const msgVideoId = message.videoId || currentAudioInfo?.videoId;
      const currentVideoId = currentAudioInfo?.videoId;
      // Only ignore if we have a current video and message is for different one
      if (currentVideoId && msgVideoId && currentVideoId !== msgVideoId) {
        return;
      }

      const duration = Number.isFinite(message.duration) && message.duration > 0
        ? message.duration
        : 0;
      const currentTime = Number.isFinite(message.currentTime)
        ? Math.max(0, duration > 0 ? Math.min(message.currentTime, duration) : message.currentTime)
        : 0;
      const position = Number.isFinite(message.position)
        ? Math.max(0, Math.min(1, message.position))
        : (duration > 0 ? Math.max(0, Math.min(1, currentTime / duration)) : 0);

      if (progressFill) {
        progressFill.style.width = (position * 100) + '%';
      }
      if (timeCurrent) {
        timeCurrent.textContent = formatTimeShort(currentTime);
      }
      if (timeTotal && duration > 0) {
        timeTotal.textContent = formatTimeShort(duration);
      }
      if (progressThumb) {
        progressThumb.style.left = (position * 100) + '%';
      }
    }
    else if (message.type === 'AUDIO_UPDATED') {
      currentAudioInfo = {
        videoId: message.videoId,
        title: message.title,
        artist: message.artist,
        url: message.audioUrl,
        formats: message.formats || [],
        currentFormatId: message.currentFormatId || null,
        audioLanguages: message.audioLanguages || []
      };
      isPlaying = true;
      calculateFilteredStats(getRefBitrate());
      updateUI();
    }
    else if (message.type === 'PLAY_STATE_CHANGED') {
      isPlaying = message.isPlaying;
      updateUI();
    }
    else if (message.type === 'PLAYBACK_SPEED_CHANGED') {
      setQuickPlaybackSpeedUI(message.speed);
    }
    else if (message.type === 'STATS_UPDATED') {
      usageHistory = message.history || {};
      calculateFilteredStats(getRefBitrate());
      updateUI();
    }
    else if (message.type === 'VOLUME_SYNCED_FROM_YT') {
      const vol = message.volume;
      hasAuthoritativePopupVolume = true;
      applyPopupVolumeState(vol);
      savePrefs({ userVolume: vol });
    }
    else if (message.type === 'REQUEST_TOGGLE_FROM_MINIPLAYER') {
      // Toggle the per-tab state (same logic as master toggle click)
      const toggleInput = masterToggle?.querySelector('input');
      if (toggleInput) {
        // Get current state and toggle it
        const currentState = toggleInput.checked;
        toggleInput.checked = !currentState;
        const newState = !currentState;
        
        // Send to content script to toggle
        sendToActiveTab({ type: 'TOGGLE_FROM_POPUP', enabled: newState });
        updateUI();
      }
    }
    else if (message.type === 'STATE_CHANGED') {
      const toggleInput = masterToggle?.querySelector('input');
      if (toggleInput) {
        toggleInput.checked = message.enabled;
        updateUI();
      }
    }
  });

  // Initial state fetch: Try active tab first, fallback to background session
  function refreshPopupState(showFeedback) {
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
      const activeTab = tabs[0];
      activeTabUrlCache = activeTab?.url || null;
      const isYouTube = activeTab?.url?.includes('youtube.com');

      if (activeTab && isYouTube) {
        szSendToTab(activeTab, { type: 'GET_STATUS' }).then((result) => {
          const response = result.ok ? result.response : null;
          if (!result.ok || !response) {
            fetchBackgroundSession();
          } else {
            currentAudioInfo = response.audioUrl ? response : null;
            if (currentAudioInfo && !currentAudioInfo.formats) currentAudioInfo.formats = [];
            isPlaying = response.isPlaying;
            setQuickPlaybackSpeedUI(response.currentSpeed || response.preferredSpeed || '1');
            if (Number.isFinite(response.volume)) {
              hasAuthoritativePopupVolume = true;
              applyPopupVolumeState(response.volume);
            }

            // SYNC MASTER TOGGLE WITH TAB'S STATE
            if (response.isEnabled !== undefined) {
              const toggleInput = masterToggle?.querySelector('input');
              if (toggleInput) toggleInput.checked = response.isEnabled;
            }

            updateUI();
          }
          if (showFeedback) {
            const btn = document.getElementById('refreshPopupBtn');
            if (btn) btn.classList.remove('spinning');
            showToast(szT('popup_refreshed'), 'success', 1500);
          }
        });
      } else {
        fetchBackgroundSession();
        if (showFeedback) {
          const btn = document.getElementById('refreshPopupBtn');
          if (btn) btn.classList.remove('spinning');
          showToast(szT('popup_refreshed'), 'success', 1500);
        }
      }
    });
  }

  const refreshPopupBtn = document.getElementById('refreshPopupBtn');

  // A refresh has to throw away what the last attempt cached, or it only
  // redraws the same failure: the format list kept for this video, the page's
  // resolved stream, and the engine's cached URL for it.
  async function clearFormatsCacheFor(videoId) {
    if (!videoId) return;
    try {
      const all = await chrome.storage.local.get(null);
      const keys = Object.keys(all).filter(
        (k) => k.startsWith('yt_formats_') && k.endsWith(`_${videoId}`)
      );
      if (keys.length) await chrome.storage.local.remove(keys);
    } catch (e) { /* best effort */ }
  }

  if (refreshPopupBtn) {
    refreshPopupBtn.addEventListener('click', async () => {
      refreshPopupBtn.classList.add('spinning');
      try {
        const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
        const tab = tabs[0];
        const videoId = extractVideoIdPopup(tab?.url);
        await clearFormatsCacheFor(videoId);
        window._dlFullData = null;
        if (tab?.id) {
          // Ask the page to re-read the video in front of him and resolve it
          // again with refresh=1, instead of showing what it already had.
          await szSendToTab(tab, { type: 'REFRESH_VIDEO' });
        }
      } catch (e) { /* best effort */ }
      refreshPopupState(true);
    });
  }

  // ---- Diagnostics: what the engine is actually working with ----
  const diagnosticsBtn = document.getElementById('diagnosticsBtn');
  const diagnosticsPanel = document.getElementById('diagnosticsPanel');
  const diagnosticsBody = document.getElementById('diagnosticsBody');
  const diagnosticsReload = document.getElementById('diagnosticsReload');

  // Nothing in this panel may print an object. The site list arrives as
  // objects, which is how "[object Object]" ended up on his screen.
  function szFormatSite(site) {
    if (site == null) return '';
    if (typeof site === 'string') return site;
    if (typeof site === 'number') return String(site);
    const name = site.site || site.name || site.domain || site.host || '';
    const count = (site.count != null) ? site.count : (site.cookies != null ? site.cookies : site.total);
    if (name && count != null) return `${name} (${count})`;
    if (name) return name;
    try { return JSON.stringify(site); } catch (e) { return ''; }
  }

  function szFormatList(list) {
    if (!Array.isArray(list)) return '';
    return list.map(szFormatSite).filter(Boolean).join(', ');
  }

  // The runtime is the one new moving part, so the panel says which state it is
  // in instead of a bare "none found" that hides a download in progress or a
  // failure with a reason.
  function szRuntimeLine(js) {
    const dl = (js && js.download) || {};
    if (js && js.found) {
      return `${js.name} ${js.version || ''}${js.path ? ' at ' + js.path : ''}`.trim();
    }
    if (dl.state === 'downloading') return 'downloading Deno now, one time, in the background';
    if (dl.state === 'failed') return `not available: ${dl.detail || 'the download failed'} (retries on the next start)`;
    if (dl.state === 'unavailable') return `not available: ${dl.detail || 'no build for this system'}`;
    if (dl.state === 'done') return `downloaded but not usable: ${dl.detail || 'unknown reason'}`;
    if (dl.state === 'disabled') {
      return 'none, and downloading one is turned off: YouTube challenge scripts may fail without a runtime';
    }
    return 'none found yet (it downloads on engine start)';
  }

  // The updater's own words are codes ("rolled_back"), which say nothing to
  // the person reading the panel. Every result gets plain words, and a
  // rollback carries the reason pip or the check gave.
  function szUpdaterWord(result) {
    const words = {
      'up-to-date': 'up to date',
      updated: 'updated',
      rolled_back: 'rolled back',
      'no-backup': 'no update: a copy of the working downloader could not be saved first'
    };
    if (words[result]) return words[result];
    return String(result == null ? '' : result).replace(/_/g, ' ');
  }

  function szRollbackLine(up) {
    const back = up.rolled_back_to ? `, still on ${up.rolled_back_to}` : '';
    // The engine always sends words now; this only covers a state file from an
    // older build, and it says that instead of blaming a log he cannot open.
    const why = up.last_error
      ? `: ${up.last_error}`
      : ' (no reason was recorded for that attempt; the engine retries it)';
    return `updater: tried ${up.latest || 'a newer release'}${back}${why}`;
  }

  function szYtdlpLine(d) {
    const y = d.ytdlp || {};
    const up = y.update || {};
    const parts = [`yt-dlp: ${y.version || '?'}`];
    if (y.stale) parts.push('old');
    if (up.latest) {
      parts.push(`latest on PyPI: ${up.latest}`);
      if (up.pending_restart) parts.push('restart pending to use it');
      else if (up.last_result === 'rolled_back') parts.push(szRollbackLine(up));
      else if (up.last_result) {
        const why = up.last_error ? `: ${up.last_error}` : '';
        parts.push(`updater: ${szUpdaterWord(up.last_result)}${why}`);
      }
    } else if (up.checked_at) {
      parts.push('up to date');
    } else {
      parts.push('no update check yet');
    }
    return parts.join(' | ');
  }

  function diagnosticsVideoId() {
    return currentAudioInfo?.videoId || extractVideoIdPopup(activeTabUrlCache) || 'none';
  }

  async function renderDiagnostics() {
    if (!diagnosticsBody) return;
    diagnosticsBody.textContent = 'Reading…';
    try {
      const res = await apiFetch('/diagnostics', { timeoutMs: 6000 });
      const d = await res.json();
      const js = d.javascript || {};
      const fail = d.last_stream_failure;
      const lines = [
        `Video in this tab: ${diagnosticsVideoId()}`,
        `Engine: ${d.engine?.version || '?'} (${d.engine?.mode || '?'}), up ${Math.round(d.engine?.uptime_s || 0)}s`,
        szYtdlpLine(d),
        `JavaScript runtime: ${szRuntimeLine(js)}`,
        `YouTube challenge scripts: ${js.ejs ? js.ejs : 'missing, so yt-dlp is asked to fetch them from GitHub'}`,
        `Saved session cookies: ${d.cookies?.present ? (szFormatList(d.cookies.sites) || 'saved') : 'none'}`,
        `Clients tried in order: ${(d.clients?.playback_attempts || []).join(' → ')}`,
        `Last client that worked: ${d.clients?.last_used || 'none yet'}`,
        fail ? `Last failure: ${fail.code} on ${fail.video_id}` : 'Last failure: none this session',
      ];
      if (fail && Array.isArray(fail.attempts)) {
        fail.attempts.forEach((a) => lines.push(`  ${a}`));
      }
      if (fail && fail.error) lines.push(`yt-dlp said: ${fail.error}`);
      diagnosticsBody.textContent = lines.join('\n');
    } catch (e) {
      diagnosticsBody.textContent = 'Could not read diagnostics: ' + (e?.message || 'engine unreachable');
    }
  }

  if (diagnosticsBtn && diagnosticsPanel) {
    diagnosticsBtn.addEventListener('click', () => {
      const open = diagnosticsPanel.style.display !== 'none';
      diagnosticsPanel.style.display = open ? 'none' : 'block';
      if (!open) renderDiagnostics();
    });
  }
  if (diagnosticsReload) {
    diagnosticsReload.addEventListener('click', () => renderDiagnostics());
  }

  // Copy video link + title for sharing
  const copyLinkBtn = document.getElementById('copyLinkBtn');
  if (copyLinkBtn) {
    copyLinkBtn.addEventListener('click', () => {
      chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
        const activeTab = tabs[0];
        const videoId = extractVideoIdPopup(activeTab?.url);
        if (!videoId) {
          showToast(szT('open_youtube_first'), 'error', 3000);
          return;
        }
        const url = 'https://www.youtube.com/watch?v=' + videoId;
        let title = (currentAudioInfo && currentAudioInfo.title) || '';
        if (!title) {
          const titleEl = document.getElementById('trackTitle');
          if (titleEl && titleEl.textContent && titleEl.textContent !== '-') title = titleEl.textContent;
        }
        if (!title) {
          title = (activeTab.title || '').replace(/\s*-\s*YouTube\s*$/, '').trim();
        }
        const text = title ? `${title}\n${url}` : url;
        const done = () => {
          lastCopiedShareText = text;
          showToast(szT('copied_link'), 'success', 2500);
        };
        const fallbackCopy = () => {
          const ta = document.createElement('textarea');
          ta.value = text;
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          try { document.execCommand('copy'); done(); }
          catch (e) { showToast(szT('could_not_copy'), 'error', 3000); }
          ta.remove();
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(done).catch(fallbackCopy);
        } else {
          fallbackCopy();
        }
      });
    });
  }

  // The service worker checks GitHub at most once a day; this only renders
  // what it has. Opening the popup does not add a request of its own.
  async function loadUpdateNotice() {
    const box = document.getElementById('updateNotice');
    if (!box) return;
    let notice = null;
    try {
      const response = await chrome.runtime.sendMessage({ type: 'GET_UPDATE_NOTICE' });
      notice = response && response.notice;
    } catch (e) {
      return;
    }
    if (!notice || !notice.updateAvailable
        || typeof globalThis.formatUpdateNotice !== 'function') {
      box.style.display = 'none';
      return;
    }
    const copy = globalThis.formatUpdateNotice(
      notice, typeof szT === 'function' ? szT : undefined
    );
    const summary = document.getElementById('updateNoticeSummary');
    const steps = document.getElementById('updateNoticeSteps');
    if (!summary || !steps) return;
    summary.textContent = copy.summary;
    summary.addEventListener('click', () => {
      try { chrome.tabs.create({ url: notice.url }); } catch (e) { /* best effort */ }
    });
    steps.textContent = '';
    copy.steps.forEach((line) => {
      const item = document.createElement('li');
      item.textContent = line;
      steps.appendChild(item);
    });
    box.style.display = 'block';
  }

  refreshPopupState(false);
  loadUpdateNotice();

  function fetchBackgroundSession() {
    chrome.runtime.sendMessage({ type: 'GET_CURRENT_AUDIO' }, (response) => {
      if (chrome.runtime.lastError) return;
      if (!response) return;
      currentAudioInfo = response.audioUrl ? response : null;
      if (currentAudioInfo && !currentAudioInfo.formats) currentAudioInfo.formats = [];
      isPlaying = response.isPlaying;
      setQuickPlaybackSpeedUI(response.currentSpeed || '1');
      usageHistory = response.history || {};
      calculateFilteredStats(getRefBitrate());
      updateUI();
    });
  }

  chrome.storage.local.get(['usageHistory'], (result) => {
    usageHistory = result.usageHistory || {};
    calculateFilteredStats(getRefBitrate());
    updateUI();
  });

  // External links
  document.querySelectorAll('.footer-credits a').forEach(link => {
    link.addEventListener('click', (e) => {
      e.preventDefault();
      chrome.tabs.create({ url: link.href });
    });
  });

  updateUI();

  // Setup Guide Handlers
  const setupGuideBtn = document.getElementById('setupGuideBtn');
  const closeGuideBtn = document.getElementById('closeGuideBtn');
  const setupGuide = document.getElementById('setupGuide');
  const manualAlert = document.getElementById('manualAlert');

  if (setupGuideBtn) {
    setupGuideBtn.addEventListener('click', () => {
      setupGuide.style.display = 'block';
    });
  }

  if (manualAlert) {
    manualAlert.addEventListener('click', () => {
      setupGuide.style.display = 'block';
    });
  }

  if (closeGuideBtn) {
    closeGuideBtn.addEventListener('click', () => {
      setupGuide.style.display = 'none';
      setupGuide.dataset.seen = 'true';
    });
  }

  // RTL Title toggle
  const rtlToggle = document.getElementById('rtlToggle');
  chrome.storage.local.get(['rtlTitleEnabled'], (result) => {
    if (rtlToggle) {
      const input = rtlToggle.querySelector('input');
      input.checked = result.rtlTitleEnabled !== false;
    }
  });
  if (rtlToggle) {
    rtlToggle.addEventListener('click', (e) => {
      e.stopPropagation();
    });
    const rtlInput = rtlToggle.querySelector('input');
    rtlInput.addEventListener('change', () => {
      const enabled = rtlInput.checked;
      savePrefs({ rtlTitleEnabled: enabled });
      sendToActiveTab({ type: 'SET_RTL_ENABLED', enabled: enabled });
    });
  }

  // Focus Mode toggles
  const FOCUS_KEYS = ['focusComments', 'focusSidebar', 'focusEndScreen', 'focusShorts'];
  const FOCUS_STORAGE = {
    focusComments: 'hideComments',
    focusSidebar: 'hideSidebar',
    focusEndScreen: 'hideEndScreen',
    focusShorts: 'hideShorts'
  };

  chrome.storage.local.get(Object.values(FOCUS_STORAGE).concat('autoplayEnabled'), (result) => {
    // Autoplay toggle
    const autoplayEl = document.getElementById('autoplayToggle');
    if (autoplayEl) {
      const input = autoplayEl.querySelector('input');
      input.checked = result.autoplayEnabled !== false;
    }
    FOCUS_KEYS.forEach(key => {
      const el = document.getElementById(key);
      if (el) {
        const input = el.querySelector('input');
        input.checked = result[FOCUS_STORAGE[key]] === true;
      }
    });
  });

  // Autoplay toggle
  const autoplayToggle = document.getElementById('autoplayToggle');
  if (autoplayToggle) {
    autoplayToggle.addEventListener('click', (e) => e.stopPropagation());
    const autoplayInput = autoplayToggle.querySelector('input');
    autoplayInput.addEventListener('change', () => {
      const enabled = autoplayInput.checked;
      savePrefs({ autoplayEnabled: enabled });
      sendToActiveTab({ type: 'SET_AUTOPLAY', enabled: enabled });
    });
  }

  // Opacity slider
  const opacitySlider = document.getElementById('opacitySlider');
  chrome.storage.local.get('miniplayerOpacity', (result) => {
    if (opacitySlider && result.miniplayerOpacity) {
      opacitySlider.value = result.miniplayerOpacity;
    }
  });
  if (opacitySlider) {
    opacitySlider.addEventListener('input', () => {
      const val = parseFloat(opacitySlider.value);
      debugLog('[POPUP] Setting opacity:', val);
      savePrefs({ miniplayerOpacity: val });
      sendToActiveTab({ type: 'SET_OPACITY', opacity: val });
    });
  }

  FOCUS_KEYS.forEach(key => {
    const el = document.getElementById(key);
    if (!el) return;
    el.addEventListener('click', (e) => e.stopPropagation());
    const input = el.querySelector('input');
    input.addEventListener('change', () => {
      const storageKey = FOCUS_STORAGE[key];
      const enabled = input.checked;
      savePrefs({ [storageKey]: enabled });
      sendToActiveTab({ type: 'SET_FOCUS_SETTING', key: storageKey, enabled: enabled });
    });
  });

  // Per-site auto-detect (#21). YouTube already has its own flow, so the
  // switch only applies to other sites.
  const autodetectToggle = document.getElementById('autodetectToggle');
  let autodetectOrigin = null;

  async function refreshAutodetectToggle() {
    if (!autodetectToggle || !globalThis.SaveZoneAutoDetect) return;
    const input = autodetectToggle.querySelector('input');
    let pageUrl = '';
    try {
      const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      pageUrl = (tabs && tabs[0] && tabs[0].url) || '';
      autodetectOrigin = globalThis.SaveZoneAutoDetect.normalizeOrigin(pageUrl);
    } catch (e) {
      autodetectOrigin = null;
    }
    let host = '';
    try { host = new URL(pageUrl).hostname; } catch (e) { host = ''; }
    const isYouTube = /(^|\.)youtube\.com$/i.test(host);
    if (!autodetectOrigin || isYouTube) {
      input.checked = false;
      input.disabled = true;
      return;
    }
    input.disabled = false;
    try {
      const result = await chrome.runtime.sendMessage({ type: 'GET_AUTODETECT' });
      const origins = (result && result.origins) || [];
      input.checked = origins.includes(autodetectOrigin);
    } catch (e) {
      input.checked = false;
    }
  }

  if (autodetectToggle) {
    autodetectToggle.addEventListener('click', (e) => e.stopPropagation());
    const autodetectInput = autodetectToggle.querySelector('input');
    autodetectInput.addEventListener('change', async () => {
      if (!autodetectOrigin) {
        autodetectInput.checked = false;
        return;
      }
      const wanted = autodetectInput.checked;
      const result = await globalThis.SaveZoneAutoDetect.toggle(
        autodetectOrigin, wanted, chrome
      );
      if (!result.ok) {
        autodetectInput.checked = !wanted;
        if (result.reason === 'denied') {
          showToast(szT('autodetect_denied'), 'error', 4000);
        }
      }
    });
    refreshAutodetectToggle();
  }

  // Download Panel Logic
  const downloadBtn = document.getElementById('downloadBtn');
  const downloadPanel = document.getElementById('downloadPanel');
  const closeDownloadBtn = document.getElementById('closeDownloadBtn');
  const downloadLoading = document.getElementById('downloadLoading');
  const downloadError = document.getElementById('downloadError');
  const downloadFormats = document.getElementById('downloadFormats');

  function isDownloadPanelOpen() {
    return !!downloadPanel && downloadPanel.style.display === 'block';
  }

  if (downloadBtn && downloadPanel) {
    downloadBtn.addEventListener('click', async () => {
      if (isRestricted) {
        showRestrictionWarning();
        return;
      }
      const isVisible = downloadPanel.style.display === 'block';
      downloadPanel.style.display = isVisible ? 'none' : 'block';
      if (settingsPanel) settingsPanel.style.display = 'none';
      if (statsPanel) statsPanel.style.display = 'none';

      if (!isVisible) {
        await fetchAndRenderFormats();
        // Recovery path: if a download is already running (e.g. popup reopened),
        // perform one status check and resume polling only when needed.
        const status = await updateActiveDownloads();
        if (status?.hasActiveDownloads) {
          startDownloadsPolling({ immediate: false });
        }
      }
      // Closing the panel no longer stops polling — live cards outside the
      // panel keep updating, and polling self-stops once everything is idle.
    });
    

  }

  if (closeDownloadBtn && downloadPanel) {
    closeDownloadBtn.addEventListener('click', () => {
      linkModeUrl = null;
      linkModeUseCookies = true;
      plLinkUrl = null;
      plLinkCookies = true;
      dlTabAdvanced && (dlTabAdvanced.style.display = '');
      const panelTitle = document.querySelector('.download-panel-title');
      if (panelTitle) panelTitle.textContent = szT('download_media');
      downloadPanel.style.display = 'none';
      // Keep polling: live download/batch cards outside the panel stay fresh.
      document.body.classList.remove('expanded');
      dlCurrentTab = 'basic';
      dlTabBasic?.classList.add('active');
      dlTabAdvanced?.classList.remove('active');
      dlBasicContent && (dlBasicContent.style.display = 'block');
      dlAdvancedContent && (dlAdvancedContent.style.display = 'none');
    });
  }

  const dlTabBasic = document.getElementById('dlTabBasic');
  const dlTabAdvanced = document.getElementById('dlTabAdvanced');
  const dlBasicContent = document.getElementById('dlBasicContent');
  const dlAdvancedContent = document.getElementById('dlAdvancedContent');

  let dlCurrentTab = 'basic';

  // Any-link mode: when set, the download panel shows formats for this
  // pasted URL instead of the current YouTube tab, and download clicks go
  // to /link/start instead of /start_download.
  let linkModeUrl = null;
  // Whether this link's site gave SaveZone permission to read its cookies. A
  // refusal means the format listing and the download both run with no
  // cookiefile at all, so a saved session for that site is never used behind
  // the user's back.
  let linkModeUseCookies = true;

  if (dlTabBasic) {
    dlTabBasic.addEventListener('click', () => {
      dlCurrentTab = 'basic';
      dlTabAdvanced?.classList.remove('active');
      dlTabBasic.classList.add('active');
      dlAdvancedContent && (dlAdvancedContent.style.display = 'none');
      dlBasicContent && (dlBasicContent.style.display = 'block');
      document.body.classList.remove('expanded');

      dlBasicTabVideo?.classList.add('active');
      dlBasicTabAudio?.classList.remove('active');
      dlBasicVideoFormats && (dlBasicVideoFormats.style.display = 'block');
      dlBasicAudioFormats && (dlBasicAudioFormats.style.display = 'none');
    });
  }

  if (dlTabAdvanced) {
    dlTabAdvanced.addEventListener('click', () => {
      dlCurrentTab = 'advanced';
      dlTabBasic?.classList.remove('active');
      dlTabAdvanced.classList.add('active');
      dlAdvancedContent && (dlAdvancedContent.style.display = 'block');
      dlBasicContent && (dlBasicContent.style.display = 'none');
      document.body.classList.add('expanded');
    });
  }

  // Basic sub-tabs (Video/Audio)
  const dlBasicTabVideo = document.getElementById('dlBasicTabVideo');
  const dlBasicTabAudio = document.getElementById('dlBasicTabAudio');
  const dlBasicVideoFormats = document.getElementById('dlBasicVideoFormats');
  const dlBasicAudioFormats = document.getElementById('dlBasicAudioFormats');

  if (dlBasicTabVideo) {
    dlBasicTabVideo.addEventListener('click', () => {
      dlBasicTabAudio?.classList.remove('active');
      dlBasicTabVideo.classList.add('active');
      dlBasicVideoFormats && (dlBasicVideoFormats.style.display = 'block');
      dlBasicAudioFormats && (dlBasicAudioFormats.style.display = 'none');
    });
  }

  if (dlBasicTabAudio) {
    dlBasicTabAudio.addEventListener('click', () => {
      dlBasicTabVideo?.classList.remove('active');
      dlBasicTabAudio.classList.add('active');
      dlBasicAudioFormats && (dlBasicAudioFormats.style.display = 'block');
      dlBasicVideoFormats && (dlBasicVideoFormats.style.display = 'none');
    });
  }

  // ---- Any-link downloader ----
  const linkInput = document.getElementById('linkInput');
  const linkFetchBtn = document.getElementById('linkFetchBtn');

  // A site that wants a signed-in session says so in its own words, and the
  // fix is that site's permission, not YouTube's button. The YouTube wording
  // stays for the YouTube paths, where it is accurate.
  function translateLinkError(code, host) {
    const key = String(code || '');
    if (key === 'SIGN_IN_REQUIRED' || key === 'SESSION_EXPIRED') {
      return szT('err_sign_in_site').replace('{site}', host || szT('this_site'));
    }
    return translateEngineError(key);
  }

  async function fetchAndRenderLinkFormats(url, useCookies = true) {
    linkModeUrl = url;
    linkModeUseCookies = useCookies !== false;
    downloadError && (downloadError.style.display = 'none');
    downloadLoading && (downloadLoading.style.display = 'flex');
    dlBasicVideoFormats && (dlBasicVideoFormats.innerHTML = '');
    dlBasicAudioFormats && (dlBasicAudioFormats.innerHTML = '');

    // Link mode has the same Basic + Advanced tabs as YouTube mode
    // (advanced download for external links, 1.9.4). No playlist hero.
    dlTabAdvanced && (dlTabAdvanced.style.display = '');
    dlCurrentTab = 'basic';
    dlTabBasic?.classList.add('active');
    dlTabAdvanced?.classList.remove('active');
    dlBasicContent && (dlBasicContent.style.display = 'block');
    dlAdvancedContent && (dlAdvancedContent.style.display = 'none');
    document.body.classList.remove('expanded');
    const plHero = document.getElementById('playlistHero');
    plHero && (plHero.style.display = 'none');
    const plDlBtn = document.getElementById('playlistDownloadBtn');
    plDlBtn && (plDlBtn.style.display = 'none');
    const panelTitle = document.querySelector('.download-panel-title');
    if (panelTitle) panelTitle.textContent = szT('download_from_link');

    try {
      const res = await apiFetch(`/link/formats?url=${encodeURIComponent(url)}&cookies=${useCookies === false ? 0 : 1}`);
      if (!res.ok) {
        let detail = szT('err_link_unsupported');
        let linkHost = '';
        try { linkHost = new URL(url).hostname.replace(/^www\./, ''); } catch (e) { }
        try {
          const err = await res.json();
          if (err && err.detail) detail = translateLinkError(err.detail, linkHost) || detail;
        } catch (e) { }
        if (detail === 'ADULT_BLOCKED') detail = szT('err_link_adult');
        if (res.status === 404 && /^Not Found/i.test(detail)) {
          // The running engine predates link downloads (old process still up).
          // Point him at the fix instead of showing FastAPI's bare "Not Found".
          let engineInfo = '';
          try {
            const ping = await apiFetch('/ping');
            if (ping && ping.ok) {
              const p = await ping.json();
              if (p && p.version) engineInfo = ` (${szT('running')}: ${p.version})`;
            }
          } catch (e) { }
          throw new Error(
            szT('err_engine_outdated_1') + engineInfo + szT('err_engine_outdated_2')
          );
        }
        throw new Error(detail);
      }
      const data = await res.json();
      downloadLoading && (downloadLoading.style.display = 'none');

      if (data && data.type === 'playlist') {
        showLinkPlaylistPicker(url, data, useCookies !== false);
        return;
      }

      const linkTitle = data.title || 'Media';
      const videoBasic = data.video_formats_all || data.video_formats_basic || [];
      const audioBasic = (data.audio_formats_all || data.audio_formats_basic || []).filter(f => f.ext !== 'webm');

      if (videoBasic.length) {
        renderFormatGroup(szT('group_video'), videoBasic, data.video_formats_all || [], url, false, linkTitle, audioBasic, dlBasicVideoFormats);
      }
      if (audioBasic.length) {
        renderFormatGroup(szT('group_audio_only'), audioBasic, data.audio_formats_all || [], url, true, linkTitle, [], dlBasicAudioFormats);
      }

      window._dlFullData = data;
      if (dlAdvancedContent) {
        dlAdvancedContent.dataset.videoId = '';
        dlAdvancedContent.dataset.title = linkTitle;
        renderAdvancedTable(data);
      }

      if (!videoBasic.length && !audioBasic.length) {
        downloadError.textContent = szT('err_no_formats');
        downloadError.style.display = 'block';
      }
    } catch (err) {
      downloadLoading && (downloadLoading.style.display = 'none');
      downloadError.textContent = friendlyError(err) || szT('err_read_link');
      downloadError.style.display = 'block';
    }
  }

  async function startLinkFetch() {
    const url = (linkInput?.value || '').trim();
    if (!url) {
      showToast(szT('err_paste_first'), 'error', 2500);
      return;
    }
    if (!/^https?:\/\//i.test(url)) {
      showToast(szT('err_http_only'), 'error', 3000);
      return;
    }
    if (settingsPanel) settingsPanel.style.display = 'none';
    if (statsPanel) statsPanel.style.display = 'none';
    if (downloadPanel) downloadPanel.style.display = 'block';

    // Reading this site's cookies needs host permission for this site. The
    // click is the user gesture Chrome wants, so ask here, once, for this host
    // only. A refusal is fine: the fetch and the download still run, with no
    // cookies at all for this site.
    let useCookies = true;
    try {
      const host = new URL(url).hostname.replace(/^www\./, '');
      const isYouTube = /(^|\.)youtube\.com$|(^|\.)youtu\.be$/.test(host);
      if (!isYouTube) {
        const allowed = await ensureSitePermission(host);
        if (allowed) {
          await syncBrowserSession(host, { quiet: true });
        } else {
          useCookies = false;
          showToast(szT('cookies_need_permission').replace('{site}', host), 'error', 6000);
        }
      }
    } catch (e) { debugLog(e); }

    fetchAndRenderLinkFormats(url, useCookies);
  }

  linkFetchBtn?.addEventListener('click', startLinkFetch);
  linkInput?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') startLinkFetch();
  });

  async function fetchAndRenderFormats() {
    linkModeUrl = null;
    linkModeUseCookies = true;
    plLinkUrl = null;
    plLinkCookies = true;
    dlTabAdvanced && (dlTabAdvanced.style.display = '');
    const plDlBtn = document.getElementById('playlistDownloadBtn');
    plDlBtn && (plDlBtn.style.display = '');
    const panelTitle = document.querySelector('.download-panel-title');
    if (panelTitle) panelTitle.textContent = szT('download_media');
    const dlBasicVideoFormats = document.getElementById('dlBasicVideoFormats');
    const dlBasicAudioFormats = document.getElementById('dlBasicAudioFormats');
    if (dlBasicVideoFormats) dlBasicVideoFormats.innerHTML = '';
    if (dlBasicAudioFormats) dlBasicAudioFormats.innerHTML = '';
    downloadLoading.style.display = 'flex';
    downloadError.style.display = 'none';

    let videoId = currentAudioInfo?.videoId;
    let tabUrl = null;
    {
      const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (activeTab?.url) tabUrl = activeTab.url;
    }
    if (!videoId && tabUrl) {
      try {
        const urlObj = new URL(tabUrl);
        videoId = urlObj.searchParams.get('v');
        if (!videoId) {
          const path = urlObj.pathname;
          const shortsMatch = path.match(/\/shorts\/([a-zA-Z0-9_-]{11})/);
          const embedMatch = path.match(/\/embed\/([a-zA-Z0-9_-]{11})/);
          videoId = shortsMatch?.[1] || embedMatch?.[1];
        }
      } catch (e) { }
    }

    // Playlist detection (independent of video detection).
    currentPlaylistId = null;
    try {
      if (tabUrl) {
        const u = new URL(tabUrl);
        const listParam = u.searchParams.get('list');
        if (listParam && listParam !== 'WL') currentPlaylistId = listParam;
      }
    } catch (e) { }

    // Official playlist page: a dedicated hero UI instead of the per-video
    // format lists (there is no single video to pick formats for).
    playlistPageMode = !videoId && !!currentPlaylistId;
    if (playlistPageMode) {
      downloadLoading.style.display = 'none';
      downloadError.style.display = 'none';
      setupPlaylistPageUI();
      return;
    }
    restoreFormatPageUI();
    updatePlaylistButton();

    if (!videoId) {
      downloadLoading.style.display = 'none';
      downloadError.textContent = szT('no_video');
      downloadError.style.display = 'block';
      return;
    }

    try {
      debugLog('[Download] Fetching formats for:', videoId);

      // Versioned + TTL'd cache: a stale-forever cache once kept showing
      // formats data captured during a broken-engine session.
      const FORMATS_CACHE_VERSION = 'v6';
      const FORMATS_CACHE_TTL_MS = 60 * 60 * 1000; // 1 hour
      const cacheKey = `yt_formats_${FORMATS_CACHE_VERSION}_${videoId}`;
      const cached = await chrome.storage.local.get(cacheKey);
      let data;

      const cachedEntry = cached && cached[cacheKey];
      if (cachedEntry && (Date.now() - cachedEntry.ts) < FORMATS_CACHE_TTL_MS) {
        debugLog('[Download] Using cached formats');
        data = cachedEntry.data;
      } else {
        const res = await apiFetch(`/formats/${videoId}`);
        debugLog('[Download] Response status:', res.status);
        if (!res.ok) {
          const errText = await res.text();
          debugLog('[Download] Error response:', errText);
          // Keep the engine's own explanation ("This video is unavailable",
          // "Requested format is not available") instead of a generic line.
          let detail = '';
          try {
            const parsed = JSON.parse(errText);
            detail = translateEngineError(parsed && parsed.detail) || '';
          } catch (_) { detail = ''; }
          const failure = new Error(detail || 'Failed to fetch formats');
          failure.status = res.status;
          throw failure;
        }
        try {
          data = await res.json();
        } catch (_) {
          throw new Error('The engine sent a format list SaveZone could not read');
        }
        debugLog('[Download] Got formats:', data);

        await savePrefs({ [cacheKey]: { data, ts: Date.now() } });

        // Drop old-version cache entries (and other videos' stale data).
        try {
          const all = await chrome.storage.local.get(null);
          const staleKeys = Object.keys(all).filter(
            (k) => k.startsWith('yt_formats_') && !k.startsWith(`yt_formats_${FORMATS_CACHE_VERSION}_`)
          );
          if (staleKeys.length) await chrome.storage.local.remove(staleKeys);
        } catch (e) { /* storage cleanup is best-effort */ }
      }

      downloadLoading.style.display = 'none';
      const videoTitle = data.title || 'YouTube_Video';
      window._dlFullData = data;

      const dlBasicVideoFormats = document.getElementById('dlBasicVideoFormats');
      const dlBasicAudioFormats = document.getElementById('dlBasicAudioFormats');

      if (dlBasicVideoFormats) dlBasicVideoFormats.innerHTML = '';
      if (dlBasicAudioFormats) dlBasicAudioFormats.innerHTML = '';

      // Use ALL formats (not deduplicated) to show every quality
      const videoBasic = data.video_formats_all || data.video_formats_basic || [];
      const audioBasic = (data.audio_formats_all || data.audio_formats_basic || []).filter(f => f.ext !== 'webm');

      if (videoBasic.length) {
        renderFormatGroup(szT('group_video'), videoBasic, data.video_formats_all || [], videoId, false, videoTitle, audioBasic, dlBasicVideoFormats);
      }
      if (audioBasic.length) {
        renderFormatGroup(szT('group_audio_only'), audioBasic, data.audio_formats_all || [], videoId, true, videoTitle, [], dlBasicAudioFormats);
      }

      if (dlAdvancedContent) {
        dlAdvancedContent.dataset.videoId = videoId;
        dlAdvancedContent.dataset.title = videoTitle;
        renderAdvancedTable(data);
      }

      if (videoBasic.length === 0 && audioBasic.length === 0) {
        downloadError.textContent = szT('no_formats');
        downloadError.style.display = 'block';
      }
    } catch (err) {
      downloadLoading.style.display = 'none';
      downloadError.textContent = friendlyError(err) || szT('err_fetch_formats');
      downloadError.style.display = 'block';
    }
  }

  function renderFormatGroup(title, formats, formatsAll, videoId, isAudio, videoTitle = 'Media', audioFormats = [], container = null) {
    if (!formats || formats.length === 0) return;

    const targetContainer = container || document.getElementById('downloadFormats');

    // Sort formats: prioritize MP4/M4A, then resolution, then known size, then codec
    const sortedFormats = [...formats].sort((a, b) => {
      const parseRes = (f) => {
        const match = (f.quality_label || '').match(/(\d+)/);
        return match ? parseInt(match[1]) : 0;
      };
      const codecRank = { 'av01': 4, 'vp9': 3, 'vp09': 3, 'avc1': 2, 'h264': 1 };
      // vcodec is a full string like "av01.0.12M.08" — match by prefix, not equality
      const codecOf = (f) => {
        const v = (f.vcodec || '').toLowerCase();
        for (const key in codecRank) {
          if (v.includes(key)) return codecRank[key];
        }
        return 0;
      };

      const aRes = parseRes(a);
      const bRes = parseRes(b);

      // Container priority: MP4/M4A first
      const aIsPreferred = isAudio ? a.ext === 'm4a' : a.ext === 'mp4';
      const bIsPreferred = isAudio ? b.ext === 'm4a' : b.ext === 'mp4';

      // Different resolution → higher res first
      if (aRes !== bRes) return bRes - aRes;

      // Same resolution → prefer MP4/M4A
      if (aIsPreferred !== bIsPreferred) return aIsPreferred ? -1 : 1;

      // Same resolution & container → prefer formats with a known filesize
      // (newer DASH itag families often report None and would otherwise win
      // the per-resolution dedupe, showing audio-only merged sizes)
      const aHasSize = a.filesize ? 1 : 0;
      const bHasSize = b.filesize ? 1 : 0;
      if (aHasSize !== bHasSize) return bHasSize - aHasSize;

      // Same resolution & container → prefer better codec
      return codecOf(b) - codecOf(a);
    });

    // Deduplicate: keep only first (best) format per resolution
    const seenResolutions = new Set();
    const filteredFormats = sortedFormats.filter(f => {
      const match = (f.quality_label || '').match(/(\d+)/);
      const res = match ? parseInt(match[1]) : 0;
      if (seenResolutions.has(res)) return false;
      seenResolutions.add(res);
      return true;
    });

    let bestIdx = 0, mediumIdx = 1;
    let qualityLabel = (idx) => {
      if (filteredFormats.length === 1) return 'Best';
      if (idx === 0) return 'Best';
      if (idx === filteredFormats.length - 1) return 'Lowest';
      return 'Medium';
    };

    // Render as table
    const table = document.createElement('table');
    table.className = 'basic-format-table';

    // Header
    const thead = document.createElement('thead');
    thead.innerHTML = `
      <tr>
        <th>${szT('col_quality')}</th>
        <th>${szT('col_size')}</th>
        <th></th>
      </tr>
    `;
    table.appendChild(thead);

    // Body
    const tbody = document.createElement('tbody');
    filteredFormats.forEach((f, idx) => {
      const tr = document.createElement('tr');

      // Quality cell
      const qualityTd = document.createElement('td');
      qualityTd.className = 'basic-quality';
      const cleanQuality = (f.quality_label || 'Unknown').replace(/\s*\d+fps$/i, '').replace(/p\d+$/i, 'p');
      const baseSizeRaw = f.filesize || 0;

      // Calculate merged size: if no embedded audio, merge with best audio automatically
      let currentSize = baseSizeRaw;
      let needsMerge = false;
      let audioSize = 0;
      if (!isAudio && !f.has_audio && audioFormats && audioFormats.length > 0) {
        audioSize = audioFormats[0].filesize || 0;
        currentSize = baseSizeRaw + audioSize;
        needsMerge = true;
      }

      // Quality cell - just quality label
      qualityTd.innerHTML = `<span style="font-weight:500;">${cleanQuality}</span>`;

      // Size cell - final size + merged indicator
      const sizeTd = document.createElement('td');
      sizeTd.className = 'basic-size';
      if (needsMerge) {
        sizeTd.innerHTML = currentSize > 0 ? formatBytes(currentSize) : '';
      } else {
        sizeTd.innerHTML = currentSize > 0 ? formatBytes(currentSize) : '';
      }

      // Download button cell
      const actionsTd = document.createElement('td');
      const btn = document.createElement('button');
      btn.className = 'dl-btn-basic';
      btn.innerHTML = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`;
      btn.addEventListener('click', async () => {
        const safeTitle = saveZoneSafeTitle(videoTitle);

        // Auto-merge with bestaudio if video has no embedded audio
        let finalFormatId = f.format_id;
        if (needsMerge) {
          finalFormatId = `${f.format_id}+bestaudio`;
        }

        const filename = `${safeTitle} - ${f.quality_label || 'format'}.${f.ext}`;

        // Check if file exists first
        try {
          const checkRes = await apiFetch(`/check_file_exists?filename=${encodeURIComponent(filename)}`);
          const checkData = await checkRes.json();

          if (checkData.exists) {
            const proceed = await showConfirmDialog(
              szT('file_exists_msg').replace('{name}', filename).replace('{new}', checkData.new_filename),
              szT('download_anyway'), szT('cancel')
            );
            if (!proceed) return;
          }
        } catch (e) {
          // Server might not be running, proceed anyway
        }

        // A pasted link to another site may need that site's own session
        // (Instagram, TikTok, a private Vimeo). Ask the browser for those
        // cookies first; YouTube keeps its own and is refreshed on open.
        if (linkModeUrl) {
          try {
            const host = new URL(linkModeUrl).hostname.replace(/^www\./, '');
            const isYouTube = /(^|\.)youtube\.com$|(^|\.)youtu\.be$/.test(host);
            if (!isYouTube) {
              // The permission was asked for when the link was fetched; here we
              // only refresh the cookies if it was granted. A refusal stands for
              // the download too: it runs with no cookies for that site.
              const origin = `https://${host}/*`;
              const granted = chrome.permissions && chrome.permissions.contains
                ? await chrome.permissions.contains({ origins: [origin] })
                : false;
              if (granted) await syncBrowserSession(host, { quiet: true });
              else linkModeUseCookies = false;
            }
          } catch (e) { debugLog(e); }
        }

        // Proceed with download
        chrome.runtime.sendMessage(linkModeUrl ? {
          type: 'DOWNLOAD_LINK',
          url: linkModeUrl,
          cookies: linkModeUseCookies ? 1 : 0,
          formatId: finalFormatId,
          title: `${f.quality_label || 'format'}.${f.ext}`,
          filename: filename,
          filesize: currentSize || f.filesize
        } : {
          type: 'DOWNLOAD_VIDEO',
          videoId: videoId,
          formatId: finalFormatId,
          title: `${f.quality_label || 'format'}.${f.ext}`,
          filename: filename,
          filesize: currentSize || f.filesize
        }, (response) => {
          if (!response || response.success === false) {
            if (response?.engineOffline) {
              setEngineConnectivity(false, { notify: true });
            } else if (response?.error === 'ADULT_BLOCKED') {
              showToast(szT('err_link_adult'), 'error', 4500);
            } else {
              showToast(szT('dl_start_failed'), 'error', 4000);
            }
            return;
          }

          if (response.status === 'already_queued') {
            showToast(szT('already_queued'));
          } else if (response.status === 'already_exists') {
            showToast(szT('already_downloaded'));
          } else if (response.renamed_old) {
            showToast(szT('renamed_old'));
	          } else {
	            btn.innerHTML = '✓';
	            btn.style.background = 'var(--accent-success)';
	            showToast(szT('download_started'));
	            startDownloadsPolling({ immediate: true, optimisticActive: true });
	            
	            // UX Enhancement: Scroll to progress bar
	            const activeSection = document.getElementById('activeDownloads');
	            if (activeSection) {
	              activeSection.style.display = 'block'; 
              setTimeout(() => {
                window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });
              }, 150);
            }
          }
        });
      });
      actionsTd.appendChild(btn);

      tr.appendChild(qualityTd);
      tr.appendChild(sizeTd);
      tr.appendChild(actionsTd);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);

    targetContainer.appendChild(table);
  }



  // Active Downloads
  const activeDownloadsSection = document.getElementById('activeDownloads');
  const activeDownloadsList = document.getElementById('activeDownloadsList');

  function formatBytes(bytes) {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
  }

  const completedDownloadsSection = document.getElementById('completedDownloads');
  const completedDownloadsList = document.getElementById('completedDownloadsList');
  const clearHistoryBtn = document.getElementById('clearHistoryBtn');
  const toggleHistoryBtn = document.getElementById('toggleHistoryBtn');
  const historyChevron = document.getElementById('historyChevron');

  if (clearHistoryBtn) {
    clearHistoryBtn.addEventListener('click', async (e) => {
      e.stopPropagation(); // Prevent toggling the accordion
      try {
        await apiFetch('/downloads/clear_history').catch(() => { });
        updateActiveDownloads(); // refresh
      } catch (e) { }
    });
  }

  if (toggleHistoryBtn) {
    toggleHistoryBtn.addEventListener('click', () => {
      if (!completedDownloadsList || !historyChevron) return;
      if (completedDownloadsList.style.display === 'none') {
        completedDownloadsList.style.display = 'block';
        historyChevron.style.transform = 'rotate(90deg)';
      } else {
        completedDownloadsList.style.display = 'none';
        historyChevron.style.transform = 'rotate(0deg)';
      }
    });
  }

  let downloadsPollEnabled = false;
  let downloadsPollTimer = null;
  let downloadsPollInFlight = false;
  let downloadsLastKnownActive = false;
  let downloadsOptimisticChecksRemaining = 0;
  // Startup grace for newly started downloads: yt-dlp may take several seconds
  // before /downloads/status first reports an active job.
  const DOWNLOADS_OPTIMISTIC_MAX_CHECKS = 15;

  function stopDownloadsPolling() {
    downloadsPollEnabled = false;
    downloadsOptimisticChecksRemaining = 0;
    if (downloadsPollTimer) {
      clearTimeout(downloadsPollTimer);
      downloadsPollTimer = null;
    }
  }

  function scheduleDownloadsPoll(delayMs) {
    if (!downloadsPollEnabled) return;
    if (downloadsPollTimer) clearTimeout(downloadsPollTimer);
    downloadsPollTimer = setTimeout(runDownloadsPoll, delayMs);
  }

  function startDownloadsPolling({ immediate = false, optimisticActive = false } = {}) {
    downloadsPollEnabled = true;
    if (optimisticActive) downloadsLastKnownActive = true;
    downloadsOptimisticChecksRemaining = optimisticActive ? DOWNLOADS_OPTIMISTIC_MAX_CHECKS : 0;
    scheduleDownloadsPoll(immediate ? 0 : 1000);
  }

  async function runDownloadsPoll() {
    if (!downloadsPollEnabled) return;
    if (downloadsPollInFlight) return;
    downloadsPollInFlight = true;
    try {
      const result = await updateActiveDownloads();
      if (!downloadsPollEnabled) return;
      if (result?.transientError) {
        if (downloadsOptimisticChecksRemaining > 0) {
          downloadsOptimisticChecksRemaining -= 1;
          scheduleDownloadsPoll(1200);
          return;
        }
        // Retry only when we previously confirmed active downloads.
        // This avoids indefinite polling when engine/status is unavailable.
        if (downloadsLastKnownActive) {
          scheduleDownloadsPoll(2000);
        } else {
          stopDownloadsPolling();
        }
      } else if (result?.hasActiveDownloads) {
        downloadsLastKnownActive = true;
        downloadsOptimisticChecksRemaining = 0;
        scheduleDownloadsPoll(1000);
      } else {
        if (downloadsOptimisticChecksRemaining > 0) {
          downloadsOptimisticChecksRemaining -= 1;
          // Give the engine a short grace window to register a just-started download.
          scheduleDownloadsPoll(900);
          return;
        }
        downloadsLastKnownActive = false;
        // Zero idle requests: once there's nothing active, stop polling entirely.
        stopDownloadsPolling();
      }
    } finally {
      downloadsPollInFlight = false;
    }
  }

  // Popup closes often; don't keep any timers around.
  window.addEventListener('unload', () => stopDownloadsPolling());

  async function updateActiveDownloads() {
    // No panel-open gate: live downloads and playlist batches should be
    // visible whenever the popup is open. Sections hide themselves when
    // empty; polling self-stops once everything is idle.

    try {
      const response = await chrome.runtime.sendMessage({ type: 'GET_ACTIVE_DOWNLOADS' });
      const downloads = response?.downloads || [];
      if (response?.engineOffline) {
        setEngineConnectivity(false, { notify: false });
      } else if (response) {
        setEngineConnectivity(true);
      }

      updatePlaylistBatches(response?.batches || [], downloads);

      // Batch-owned downloads are represented in the batch card / batch
      // history row instead of individual rows.
      const activeList = downloads.filter(d => (d.state === 'in_progress' || d.state === 'paused') && !d.batch_id);
      const historyList = downloads.filter(d => ['finished', 'cancelled', 'error', 'already_exists'].includes(d.state) && !d.batch_id);

      // Finished/cancelled batches land in Recent Activity, styled like
      // the single-download history rows.
      const terminalBatches = (response?.batches || []).filter(b => b.state === 'finished' || b.state === 'cancelled');
      const batchHistoryHtml = terminalBatches.map(b => {
        const stats = b.stats || { done: 0, failed: 0, total: 0 };
        const safeTitle = escapeHTML(b.title || 'Playlist');
        const isFinished = b.state === 'finished';
        const icon = isFinished ? '✓' : '✗';
        const color = isFinished ? 'var(--accent-success)' : 'var(--text-muted)';
        const failed = (b.entries || []).filter(e => e.status === 'error');
        const tooltip = failed.length ? '\nFailed: ' + failed.map(f => f.title).join('\n') : '';
        const skippedCount = (b.entries || []).filter(e => e.status === 'skipped').length;
        const failedCount = failed.length;
        const extras = [
          skippedCount ? `${skippedCount} ${szT('batch_skipped')}` : '',
          failedCount ? `${failedCount} ${szT('batch_failed')}` : ''
        ].filter(Boolean).join(' · ');
        const countText = (isFinished ? `${stats.done}/${stats.total}` : `cancelled · ${stats.done}/${stats.total}`)
          + (extras ? ` · ${extras}` : '');
        return `
        <div style="display:flex; align-items:center; justify-content:space-between; padding: 5px 2px; border-bottom: 1px solid rgba(255,255,255,0.03); gap:6px;">
          <div style="display:flex; align-items:center; gap:6px; overflow:hidden;">
             <span style="color:${color}; font-weight:700; font-size:10px; width:12px; text-align:center;">${icon}</span>
             <div style="font-size: 9px; color: var(--text-secondary); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" dir="auto" title="${safeTitle}${tooltip}">🎼 ${safeTitle}</div>
          </div>
          <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
             <span style="font-size:8px; color:var(--text-muted);">${countText}</span>
             ${b.dir ? `<button class="reveal-btn" data-path="${encodeURIComponent(b.dir)}" style="background:var(--bg-elevated); border:1px solid var(--border-subtle); color:var(--text-primary); border-radius:3px; padding:2px 5px; cursor:pointer; font-size:8px; transition:all 0.15s;" title="Open folder">📂</button>` : ''}
          </div>
        </div>`;
      }).join('');

      const buildActiveHtml = (list) => list.map(d => {
        const safeName = escapeHTML(d.name || 'Download');
        const percent = isNaN(d.percent) ? 0 : d.percent;
        const speed = d.speed || '';
        const totalStr = d.totalBytes > 0 ? formatBytes(d.totalBytes) : '';

        return `
        <div class="active-download-item">
          <div class="active-download-name" dir="auto" title="${safeName}">${safeName}</div>
          <div class="active-download-progress">
            <div class="active-download-bar">
              <div class="active-download-fill" style="width: ${percent}%; ${d.state === 'paused' ? 'background:#ffa500;' : ''}"></div>
            </div>
            <span class="active-download-percent" ${d.state === 'paused' ? 'style="color:#ffa500"' : ''}>${percent}%</span>
          </div>
          <div style="display:flex; justify-content:space-between; align-items:center; margin-top:4px;">
            <div class="active-download-size" ${d.state === 'paused' ? 'style="color:#ffa500"' : ''}>
              ${d.state === 'paused' ? 'Paused' : (totalStr ? formatBytes(d.received || 0) + ' / ' + totalStr : 'Downloading...')}
            </div>
            <div style="font-size:10px; color:var(--text-muted);">${speed}</div>
          </div>
          ${d.phase ? `<div style="font-size:9px; color:var(--accent-primary); margin-top:2px;">${escapeHTML(d.phase)}</div>` : ''}
            <div style="display:flex; gap:6px;">
              ${d.state === 'in_progress' ?
            `<button class="dl-ctrl-btn dl-pause-btn" data-id="${d.id}" title="Pause">
                   <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1" stroke-linecap="round"><rect x="6" y="4" width="4" height="16"></rect><rect x="14" y="4" width="4" height="16"></rect></svg>
                 </button>` :
            `<button class="dl-ctrl-btn dl-resume-btn" data-id="${d.id}" title="Resume">
                   <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"></polygon></svg>
                 </button>`
          }
              <button class="dl-ctrl-btn dl-cancel-btn" data-id="${d.id}" title="Cancel">
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
              </button>
            </div>
          </div>
        </div>
      `}).join('');

      const buildHistoryHtml = (list) => list.map(d => {
        const name = d.name || 'Download';
        const totalStr = d.totalBytes > 0 ? formatBytes(d.totalBytes) : '';

        let statusIcon = '';
        let statusColor = '';
        let errorHint = '';
        if (d.state === 'finished' || d.state === 'already_exists') { statusIcon = '✓'; statusColor = 'var(--accent-success)'; }
        if (d.state === 'cancelled') { statusIcon = '✗'; statusColor = 'var(--text-muted)'; }
        if (d.state === 'error') {
          statusIcon = '!';
          statusColor = '#ff4a4a';
          if (d.error && /operation not permitted|permission denied|disk access|read-only|not permitted/i.test(d.error)) {
            errorHint = 'macOS: grant Full Disk Access to the engine/Terminal — see README';
          } else if (d.error) {
            errorHint = d.error.length > 120 ? d.error.slice(0, 120) + '...' : d.error;
          }
        }

        const isComplete = d.state === 'finished' || d.state === 'already_exists';

        const safeName = escapeHTML(d.name || 'Download');
        return `
        <div style="display:flex; align-items:center; justify-content:space-between; padding: 5px 2px; border-bottom: 1px solid rgba(255,255,255,0.03); gap:6px;">
          <div style="display:flex; align-items:center; gap:6px; overflow:hidden;">
             <span style="color:${statusColor}; font-weight:700; font-size:10px; width:12px; text-align:center;">${statusIcon}</span>
             <div style="font-size: 9px; color: var(--text-secondary); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" dir="auto" title="${safeName}${errorHint ? '\n' + escapeHTML(errorHint) : ''}">${safeName}</div>
          </div>
          <div style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
             ${isComplete && totalStr ? `<span style="font-size:8px; color:var(--text-muted);">${totalStr}</span>` : ''}
${isComplete && d.path ? `
                <button class="reveal-btn" data-path="${encodeURIComponent(d.path)}" style="background:var(--bg-elevated); border:1px solid var(--border-subtle); color:var(--text-primary); border-radius:3px; padding:2px 5px; cursor:pointer; font-size:8px; transition:all 0.15s;" title="Reveal in Finder">📂</button>
             ` : !isComplete ? `<span style="font-size:8px; color:${statusColor}; text-transform:capitalize;">${d.state}${errorHint ? ' ⓘ' : ''}</span>` : ''}
             ${d.state === 'error' ? `<button class="copy-diag-btn" data-diag="${encodeURIComponent(JSON.stringify({ name: d.name, state: d.state, error: d.error || null, percent: d.percent, at: d.completedTime || null, engine: window._lastEngineVersion || null }))}" style="background:var(--bg-elevated); border:1px solid var(--border-subtle); color:var(--text-primary); border-radius:3px; padding:2px 5px; cursor:pointer; font-size:8px;" title="${escapeHTML(szT('copy_details'))}">⧉</button>` : ''}
          </div>
        </div>
        `
      }).join('');

      if (activeList.length > 0) {
        activeDownloadsSection.style.display = 'block';
        activeDownloadsList.innerHTML = buildActiveHtml(activeList);
        scheduleDownloadsPoll(1000);
      } else {
        activeDownloadsSection.style.display = 'none';
        activeDownloadsList.innerHTML = '';
        stopDownloadsPolling();
      }

      if (historyList.length > 0 || batchHistoryHtml) {
        if (completedDownloadsSection) completedDownloadsSection.style.display = 'block';
        if (completedDownloadsList) completedDownloadsList.innerHTML = batchHistoryHtml + buildHistoryHtml(historyList);
      } else {
        if (completedDownloadsSection) completedDownloadsSection.style.display = 'none';
        if (completedDownloadsList) completedDownloadsList.innerHTML = '';
      }

      // Attach listeners for action buttons in both lists
      [activeDownloadsList, completedDownloadsList].forEach(container => {
        if (!container) return;
        container.querySelectorAll('.dl-pause-btn').forEach(btn => {
          btn.addEventListener('click', (e) => {
            const id = e.currentTarget.getAttribute('data-id');
            if (id) {
              apiFetch(`/downloads/${id}/pause`)
                .then(() => updateActiveDownloads())
                .catch(() => { });
            }
          });
        });
        container.querySelectorAll('.dl-resume-btn').forEach(btn => {
          btn.addEventListener('click', (e) => {
            const id = e.currentTarget.getAttribute('data-id');
            if (id) {
              apiFetch(`/downloads/${id}/resume`)
                .then(() => updateActiveDownloads())
                .catch(() => { });
            }
          });
        });
        container.querySelectorAll('.dl-cancel-btn').forEach(btn => {
          btn.addEventListener('click', (e) => {
            const id = e.currentTarget.getAttribute('data-id');
            if (id) {
              apiFetch(`/downloads/${id}/cancel`)
                .then(() => updateActiveDownloads())
                .catch(() => { });
            }
          });
        });

        // A failure the user can send back verbatim: the diagnostic line is
        // copied, never a cookie or a path they did not ask for.
        container.querySelectorAll('.copy-diag-btn').forEach(btn => {
          btn.addEventListener('click', (e) => {
            const raw = e.currentTarget.getAttribute('data-diag');
            if (!raw) return;
            const text = decodeURIComponent(raw);
            const done = () => showToast(szT('copied_link'), 'success', 2500);
            try {
              navigator.clipboard.writeText(text).then(done).catch(() => showToast(szT('could_not_copy'), 'error', 3000));
            } catch (err) {
              showToast(szT('could_not_copy'), 'error', 3000);
            }
          });
        });

        // Attach listeners for reveal buttons
        const revealBtns = container.querySelectorAll('.reveal-btn');
        revealBtns.forEach(btn => {
          btn.addEventListener('click', (e) => {
            const encodedPath = e.target.getAttribute('data-path') || e.currentTarget.getAttribute('data-path');
            if (encodedPath) {
              const path = decodeURIComponent(encodedPath);
              apiFetch('/reveal?path=' + encodeURIComponent(path)).catch(() => { });
            }
          });
        });
      });

	      const hasActiveBatches = (window._lastBatches || []).some(
            b => b.state === 'running' || b.state === 'paused'
          );
	      return {
	        hasActiveDownloads: activeList.length > 0 || hasActiveBatches,
	        activeCount: activeList.length,
	        historyCount: historyList.length
	      };
		    } catch (e) {
		      setEngineConnectivity(false, { notify: false });
		      activeDownloadsSection.style.display = 'none';
		      if (completedDownloadsSection) completedDownloadsSection.style.display = 'none';
		      return { hasActiveDownloads: false, activeCount: 0, historyCount: 0, transientError: true };
		    }
		  }
  // ── Playlist batch downloads ─────────────────────────────────────────

  function updatePlaylistButton() {
    const btn = document.getElementById('playlistDownloadBtn');
    if (!btn) return;
    // On playlist pages the picker owns the UI; the compact button is for
    // watch pages that happen to sit inside a playlist (opens the picker).
    btn.style.display = (!playlistPageMode && currentPlaylistId) ? 'block' : 'none';
  }

  let plKind = 'audio';
  let plInfo = null;
  // A pasted playlist link reuses the same picker and progress as a playlist
  // page, but it starts through /link/playlist/start with its own URL and the
  // cookie decision made at the Fetch click.
  let plLinkUrl = null;
  let plLinkCookies = true;

  function setupPlaylistPageUI() {
    showPlaylistPicker(true);
  }

  function showPlaylistPicker(onPlaylistPage) {
    // Hide the per-video format UI — the picker replaces it.
    for (const id of ['dlBasicSubtabs', 'dlBasicVideoFormats', 'dlBasicAudioFormats']) {
      const el = document.getElementById(id);
      if (el) el.style.display = 'none';
    }
    const tabsRow = document.querySelector('.download-tabs');
    if (tabsRow) tabsRow.style.display = 'none';
    const compact = document.getElementById('playlistDownloadBtn');
    if (compact) compact.style.display = 'none';

    const hero = document.getElementById('playlistHero');
    if (!hero) return;
    hero.style.display = 'block';
    const back = document.getElementById('plBackBtn');
    if (back) back.style.display = onPlaylistPage ? 'none' : 'block';

    const titleEl = document.getElementById('playlistHeroTitle');
    const countEl = document.getElementById('playlistHeroCount');
    if (titleEl) titleEl.textContent = szT('playlist');
    if (countEl) countEl.textContent = szT('resolving');
    plInfo = null;
    setPlKind('audio');

    if (!currentPlaylistId) return;
    (async () => {
      const info = await fetchPlaylistInfo(currentPlaylistId);
      if (!info) {
        if (countEl) countEl.textContent = szT('resolve_failed');
        return;
      }
      plInfo = info;
      if (titleEl) titleEl.textContent = info.title;
      if (countEl) countEl.textContent = `${info.count} ${szT('videos_count')}`;
      renderPlQuality();
    })();
  }

  async function fetchPlaylistInfo(playlistId, force = false) {
    // Cached until the user explicitly presses ↻ — playlists rarely change
    // and re-resolving costs seconds on YouTube's slow days.
    const storageKey = `pl_info_v1_${playlistId}`;
    if (!force) {
      // Memory cache first (instant within a popup session)…
      const mem = playlistInfoCache.get(playlistId);
      if (mem) return mem;
      // …then the persistent cache (instant across popup reopens).
      try {
        const stored = await chrome.storage.local.get(storageKey);
        const entry = stored && stored[storageKey];
        if (entry && entry.data) {
          playlistInfoCache.set(playlistId, entry.data);
          return entry.data;
        }
      } catch (e) { /* storage is best-effort */ }
    } else {
      playlistInfoCache.delete(playlistId);
      try { chrome.storage.local.remove(storageKey); } catch (e) { /* ignore */ }
    }
    try {
      const refreshParam = force ? '&refresh=true' : '';
      const res = await apiFetch(`/playlist/info?playlist_id=${encodeURIComponent(playlistId)}${refreshParam}`);
      const data = await res.json();
      if (!res.ok || typeof data.count !== 'number') return null;
      const info = {
        title: data.title,
        count: data.count,
        audio_formats: data.audio_formats || [],
        video_formats: data.video_formats || [],
        ts: Date.now(),
      };
      playlistInfoCache.set(playlistId, info);
      try {
        savePrefs({ [storageKey]: { data: info, ts: info.ts } });
      } catch (e) { /* best-effort */ }
      return info;
    } catch (e) {
      debugLog(e);
      return null;
    }
  }

  function showLinkPlaylistPicker(url, data, useCookies) {
    plLinkUrl = url;
    plLinkCookies = useCookies !== false;
    const audioFormats = data.audio_formats || [];
    const videoFormats = data.video_formats || [];
    plInfo = {
      title: data.title || szT('playlist'),
      count: data.count || (data.entries || []).length,
      audio_formats: audioFormats,
      video_formats: videoFormats,
    };
    for (const id of ['dlBasicSubtabs', 'dlBasicVideoFormats', 'dlBasicAudioFormats']) {
      const el = document.getElementById(id);
      if (el) el.style.display = 'none';
    }
    const tabsRow = document.querySelector('.download-tabs');
    if (tabsRow) tabsRow.style.display = 'none';
    const compact = document.getElementById('playlistDownloadBtn');
    if (compact) compact.style.display = 'none';
    const hero = document.getElementById('playlistHero');
    if (hero) hero.style.display = 'block';
    const back = document.getElementById('plBackBtn');
    if (back) back.style.display = 'none';
    const titleEl = document.getElementById('playlistHeroTitle');
    if (titleEl) titleEl.textContent = plInfo.title;
    const countEl = document.getElementById('playlistHeroCount');
    if (countEl) countEl.textContent = `${plInfo.count} ${szT('videos_count')}`;

    // Partial selection: from/to, defaulting to the whole playlist.
    let rangeRow = document.getElementById('plLinkRange');
    if (!rangeRow) {
      rangeRow = document.createElement('div');
      rangeRow.id = 'plLinkRange';
      rangeRow.style.cssText = 'display:flex; gap:4px; align-items:center; margin:6px 0 2px;';
      rangeRow.innerHTML = '<span style="font-size:9px;color:var(--text-muted);margin-right:4px;white-space:nowrap;">' + szT('pl_range_label') + '</span>'
        + '<input id="plLinkFrom" type="number" min="1" style="width:48px;font-size:10px;padding:2px 4px;">'
        + '<span style="font-size:9px;color:var(--text-muted);">-</span>'
        + '<input id="plLinkTo" type="number" min="1" style="width:48px;font-size:10px;padding:2px 4px;">';
      const list = document.getElementById('plQualityList');
      if (hero && list) hero.insertBefore(rangeRow, list);
    }
    rangeRow.style.display = 'flex';
    const fromEl = document.getElementById('plLinkFrom');
    const toEl = document.getElementById('plLinkTo');
    if (fromEl) fromEl.value = 1;
    if (toEl) toEl.value = plInfo.count || 1;

    setPlKind(videoFormats.length ? 'video' : 'audio');
    if (!videoFormats.length && !audioFormats.length) {
      showToast(szT('no_formats'), 'error', 4000);
    }
  }

  function setPlKind(kind) {
    plKind = kind;
    document.getElementById('plKindAudio')?.classList.toggle('active', kind === 'audio');
    document.getElementById('plKindVideo')?.classList.toggle('active', kind === 'video');
    renderPlQuality();
  }

  function plEstimateFor(entry) {
    // Per-video estimate from the representative first video.
    let per = entry.filesize || 0;
    if (plKind === 'video' && entry && !entry.has_audio) {
      per += (plInfo?.audio_formats?.[0]?.filesize) || 0;
    }
    return per;
  }

  function renderPlQuality() {
    const list = document.getElementById('plQualityList');
    if (!list) return;
    // Single loading indicator: the count line above says "Resolving…";
    // keep the list itself empty until data arrives.
    if (!plInfo) { list.innerHTML = ''; return; }

    const fmts = plKind === 'audio' ? plInfo.audio_formats : plInfo.video_formats;
    if (!fmts.length) {
      list.innerHTML = `<div style="font-size:9px; color:var(--text-muted); text-align:center; padding:8px;">${szT('no_formats')}</div>`;
      return;
    }

    // Each quality row carries its own download button — same shape as the
    // single-video basic tab. The labels come from ONE entry's formats, so
    // they are worded as the ceiling: "up to 1080p" is what every video in
    // the playlist will get (or the best it has), not "all of them are 1080p".
    const upto = szT('pl_upto');
    list.innerHTML = fmts.map(f => {
      const per = plEstimateFor(f);
      const total = per * (plInfo.count || 0);
      const perStr = per > 0 ? `≈ ${formatBytes(per)}/video` : '';
      const totalStr = total > 0 ? ` · ≈ ${formatBytes(total)} total` : '';
      return `
        <div class="pl-quality-row" data-pl-fmt="${f.format_id}">
          <div style="flex:1; min-width:0;">
            <div style="font-size:10px; color:var(--text-primary); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${upto} ${escapeHTML(f.quality_label || f.format_id)} <span style="color:var(--text-muted);">· ${escapeHTML(f.ext || '')}</span></div>
            <div style="font-size:8px; color:var(--text-muted); white-space:nowrap;">${perStr}${totalStr}</div>
          </div>
          <button class="dl-btn-basic" data-pl-dl="${f.format_id}" title="Download all ${plInfo.count} videos in this quality" style="flex-shrink:0; display:flex; align-items:center; gap:3px; padding:4px 7px;">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
            <span style="font-size:9px; font-weight:600;">${plInfo.count}</span>
          </button>
        </div>`;
    }).join('');

    list.querySelectorAll('[data-pl-dl]').forEach(btn =>
      btn.addEventListener('click', () => {
        const fid = btn.dataset.plDl;
        const entry = fmts.find(f => String(f.format_id) === String(fid));
        if (entry) startPlaylistBatch(entry);
      })
    );
  }

  function restoreFormatPageUI() {
    for (const id of ['dlBasicSubtabs', 'dlBasicVideoFormats']) {
      const el = document.getElementById(id);
      if (el) el.style.display = 'flex';
    }
    const audioList = document.getElementById('dlBasicAudioFormats');
    if (audioList) audioList.style.display = 'none'; // sub-tab controls it
    const tabsRow = document.querySelector('.download-tabs');
    if (tabsRow) tabsRow.style.display = 'flex';
    const hero = document.getElementById('playlistHero');
    if (hero) hero.style.display = 'none';
  }

  // What the picked quality means, so the engine can ask every entry for it.
  // The format id belongs to the playlist's first video and is missing from
  // other entries; the numbers below are true of the whole batch.
  function plFormatSpec(entry) {
    const spec = {};
    if (plKind === 'video') {
      if (Number(entry.height) > 0) spec.height = Number(entry.height);
      if (Number(entry.fps) > 0) spec.fps = Number(entry.fps);
      spec.has_audio = !!entry.has_audio;
    } else if (Number(entry.abr) > 0) {
      spec.abr = Number(entry.abr);
    }
    if (entry.ext) spec.ext = String(entry.ext);
    return spec;
  }

  async function startPlaylistBatch(entry) {
    if ((!currentPlaylistId && !plLinkUrl) || !plInfo || !entry) {
      showToast(szT('pick_quality'), 'error', 3000);
      return;
    }
    const formatId = plKind === 'audio'
      ? String(entry.format_id)
      : (entry.has_audio ? String(entry.format_id) : `${entry.format_id}+bestaudio`);
    const formatSpec = plFormatSpec(entry);
    const per = plEstimateFor(entry);

    // A pasted playlist can be taken whole or as a range of its entries.
    let from = 1;
    let to = plInfo.count || 0;
    if (plLinkUrl) {
      const fromEl = document.getElementById('plLinkFrom');
      const toEl = document.getElementById('plLinkTo');
      from = parseInt(fromEl && fromEl.value, 10) || 1;
      to = parseInt(toEl && toEl.value, 10) || to;
      if (from < 1) from = 1;
      if (to > (plInfo.count || to)) to = plInfo.count || to;
      if (to < from) to = from;
    }
    const wanted = Math.max(1, to - from + 1);
    const total = per * wanted;
    const sizeLine = per > 0 ? `\n≈ ${formatBytes(per)}${szT('per_video')} · ≈ ${formatBytes(total)} ${szT('total_word')}` : '';

    const ok = await showConfirmDialog(
      szT('pl_download_q').replace('{title}', plInfo.title).replace('{count}', wanted).replace('{quality}', szT('pl_upto') + ' ' + (entry.quality_label || formatId)).replace('{sizeline}', sizeLine),
      szT('download_n').replace('{n}', wanted), szT('cancel')
    );
    if (!ok) return;

    // A batch is the longest run of YouTube requests SaveZone makes, so the
    // session is refreshed right before it starts rather than when the popup
    // happened to open.
    if (!plLinkUrl) {
      try {
        const prefs = await new Promise((resolve) => chrome.storage.local.get(['sessionSyncEnabled'], resolve));
        if (prefs && prefs.sessionSyncEnabled && await sessionNeedsRefresh()) {
          await syncBrowserSession('youtube.com', { quiet: true });
        }
      } catch (e) { debugLog(e); }
    }

    const startBody = plLinkUrl
      ? { url: plLinkUrl, kind: plKind, format_id: formatId, format_spec: formatSpec, start: from, end: to, cookies: plLinkCookies ? 1 : 0 }
      : { playlist_id: currentPlaylistId, kind: plKind, format_id: formatId, format_spec: formatSpec };
    const startUrl = plLinkUrl ? '/link/playlist/start' : '/playlist/start';

    try {
      const res = await apiFetch(startUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(startBody)
      });
      const data = await res.json();
      if (res.ok && data.batch_id) {
        showToast(`${szT('playlist_started')} ${data.total} ${szT('videos_count')}`);
        if (data.capped && data.cap) {
          showToast(szT('mix_capped').replace('{n}', data.cap), 'error', 6000);
        }
        startDownloadsPolling({ immediate: true, optimisticActive: true });
      } else {
        const why = translateEngineError(data.detail) || szT('unknown_error');
        showToast(`${szT('playlist_failed')}: ${why}`, 'error', 4500);
      }
    } catch (e) {
      debugLog(e);
      showToast(szT('engine_reach_failed'), 'error', 4500);
    }
  }

  function wirePlaylistButton() {
    // Watch pages: compact button opens the same quality picker.
    document.getElementById('playlistDownloadBtn')?.addEventListener('click', () => {
      if (currentPlaylistId) showPlaylistPicker(false);
    });
    // Picker controls.
    document.getElementById('plKindAudio')?.addEventListener('click', () => setPlKind('audio'));
    document.getElementById('plKindVideo')?.addEventListener('click', () => setPlKind('video'));
    document.getElementById('plBackBtn')?.addEventListener('click', async () => {
      restoreFormatPageUI();
      updatePlaylistButton();
      await fetchAndRenderFormats();
    });

    // Explicit re-resolve: clears every cache layer and refetches.
    document.getElementById('plRefreshBtn')?.addEventListener('click', async () => {
      if (!currentPlaylistId) return;
      const countEl = document.getElementById('playlistHeroCount');
      if (countEl) countEl.textContent = szT('reresolving');
      const info = await fetchPlaylistInfo(currentPlaylistId, true);
      if (!info) {
        if (countEl) countEl.textContent = szT('resolve_failed2');
        return;
      }
      const titleEl = document.getElementById('playlistHeroTitle');
      if (titleEl) titleEl.textContent = info.title;
      if (countEl) countEl.textContent = `${info.count} ${szT('videos_count')}`;
      renderPlQuality();
    });
  }
  wirePlaylistButton();

  // Show live downloads/batches immediately on popup open — not only
  // after the user opens the download panel.
  (async () => {
    try {
      const status = await updateActiveDownloads();
      if (status?.hasActiveDownloads) {
        startDownloadsPolling({ immediate: false });
      }
    } catch (e) {
      // Engine may be offline; the sections stay hidden.
    }
  })();

  function updatePlaylistBatches(batches, downloads) {
    window._lastBatches = batches; // full list drives the polling decision
    // This section is for ACTIVE batches only — terminal batches are
    // rendered as rows in Recent Activity instead.
    batches = (batches || []).filter(b => b.state === 'running' || b.state === 'paused');
    const section = document.getElementById('playlistBatches');
    const list = document.getElementById('playlistBatchesList');
    if (!section || !list) return;

    if (!batches.length) {
      section.style.display = 'none';
      list.innerHTML = '';
      return;
    }
    section.style.display = 'block';

    const dlById = new Map((downloads || []).map(d => [d.id, d]));

    list.innerHTML = batches.map(b => {
      const stats = b.stats || { done: 0, failed: 0, total: 0 };
      const safeTitle = escapeHTML(b.title || 'Playlist');
      const current = (b.entries || []).find(e => e.status === 'downloading');
      const currentDl = current?.dl_id ? dlById.get(current.dl_id) : null;
      const currentPct = currentDl && !isNaN(currentDl.percent) ? currentDl.percent : 0;
      const isRunning = b.state === 'running';
      const isPaused = b.state === 'paused';
      const isTerminal = b.state === 'finished' || b.state === 'cancelled';

      // Overall progress: finished videos + the fraction of the current one.
      const overall = stats.total > 0
        ? Math.min(100, ((stats.done + (isRunning ? currentPct / 100 : 0)) / stats.total) * 100)
        : 0;

      const failed = (b.entries || []).filter(e => e.status === 'error');
      const failedStr = failed.length
        ? ` · <span style="color:var(--accent-danger)" title="${escapeHTML(failed.map(f => f.title).join('\n'))}">${failed.length} failed</span>`
        : '';

      const entryList = b.entries || [];
      const currentPos = current ? entryList.indexOf(current) + 1 : 0;
      const finishedCount = stats.done + (stats.failed || 0);
      const startedAt = Number(b.created_at) || 0;
      const elapsed = startedAt ? Math.max(1, Date.now() / 1000 - startedAt) : 0;
      const perItem = finishedCount > 0 ? elapsed / finishedCount : 0;
      const leftCount = Math.max(0, stats.total - finishedCount);
      const etaText = (perItem > 0 && leftCount > 0 && isRunning)
        ? formatTime(perItem * leftCount)
        : '';
      const posText = currentPos > 0 ? `${currentPos}/${stats.total}` : '';
      const paceNote = isRunning ? szT('batch_pace_note') : '';

      const currentLine = (current && !isTerminal)
        ? `<div class="active-download-name" dir="auto" title="${escapeHTML(current.title)}" style="font-size:9px; color:var(--text-muted); margin:3px 0 1px;">▼ ${escapeHTML(current.title)}</div>
           <div class="active-download-progress" style="margin:0;">
             <div class="active-download-bar"><div class="active-download-fill" style="width:${currentPct}%"></div></div>
             <span class="active-download-percent" style="font-size:9px;" title="${escapeHTML(paceNote)}">${currentPct}%${currentDl?.speed ? ' · ' + escapeHTML(currentDl.speed) : ''}${posText ? ' · ' + posText : ''}${etaText ? ' · ' + escapeHTML(szT('eta_left').replace('{time}', etaText)) : ''}</span>
           </div>`
        : '';

      const stateChip = isRunning ? '● downloading' : isPaused ? '⏸ paused' : b.state === 'finished' ? '✓ completed' : '✕ cancelled';
      const chipColor = isRunning ? 'var(--accent-success)' : isPaused ? '#ffa500' : b.state === 'finished' ? 'var(--accent-success)' : 'var(--text-muted)';

      let buttons = '';
      if (isRunning) {
        buttons = `<button class="dl-ctrl-btn dl-pause-btn" data-batch-pause="${b.id}" title="Pause after current video">
                     <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1" stroke-linecap="round"><rect x="6" y="4" width="4" height="16"></rect><rect x="14" y="4" width="4" height="16"></rect></svg>
                   </button>
                   <button class="dl-ctrl-btn dl-cancel-btn" data-batch-cancel="${b.id}" title="Cancel batch">
                     <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
                   </button>`;
      } else if (isPaused) {
        buttons = `<button class="dl-ctrl-btn dl-resume-btn" data-batch-resume="${b.id}" title="Resume">
                     <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"></polygon></svg>
                   </button>
                   <button class="dl-ctrl-btn dl-cancel-btn" data-batch-cancel="${b.id}" title="Cancel batch">
                     <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
                   </button>`;
      }

      return `
        <div class="active-download-item">
          <div class="active-download-name" dir="auto" title="${safeTitle}">
            ${safeTitle} <span style="color:${chipColor}; font-size:9px;">· ${stateChip}</span>
          </div>
          <div class="active-download-progress">
            <div class="active-download-bar"><div class="active-download-fill" style="width:${overall.toFixed(1)}%; ${isPaused ? 'background:#ffa500;' : ''}"></div></div>
            <span class="active-download-percent">${stats.done}/${stats.total}${failedStr}</span>
          </div>
          ${currentLine}
          <div style="display:flex; gap:6px; justify-content:flex-end; margin-top:4px;">${buttons}</div>
        </div>`;
    }).join('');

    const refresh = () => startDownloadsPolling({ immediate: true });

    list.querySelectorAll('[data-batch-cancel]').forEach(el =>
      el.addEventListener('click', async () => {
        // Cancelling a whole batch deserves a confirmation.
        const ok = await showConfirmDialog(szT('cancel_batch_q'), szT('cancel_batch'), szT('keep_going'));
        if (!ok) return;
        apiFetch(`/playlist/batches/${el.dataset.batchCancel}/cancel`, { method: 'POST' })
          .then(refresh).catch(() => {});
      })
    );
    list.querySelectorAll('[data-batch-pause]').forEach(el =>
      el.addEventListener('click', () => {
        apiFetch(`/playlist/batches/${el.dataset.batchPause}/pause`, { method: 'POST' })
          .then(refresh).catch(() => {});
        showToast(szT('pausing_after'), '', 2500);
      })
    );
    list.querySelectorAll('[data-batch-resume]').forEach(el =>
      el.addEventListener('click', () => {
        apiFetch(`/playlist/batches/${el.dataset.batchResume}/resume`, { method: 'POST' })
          .then(refresh).catch(() => {});
      })
    );
  }

  let advSortColumn = 'quality';
  let advSortDirection = 'desc';
  let advSubTab = 'video';

  function renderAdvancedTable(data) {
    const container = document.getElementById('dlAdvancedContent');
    if (!container) return;

    const videoId = container.dataset.videoId;
    const videoTitle = container.dataset.title || 'YouTube';

    const videoFormats = data.video_formats_all || [];
    const audioFormats = data.audio_formats_all || [];
    const formats = advSubTab === 'video' ? videoFormats : audioFormats;

    const isVideo = advSubTab === 'video';
    const cols = isVideo
      ? [
        { key: 'id', label: 'ID' },
        { key: 'quality', label: szT('col_quality') },
        { key: 'fps', label: szT('col_fps') },
        { key: 'hasAudio', label: szT('col_audio') },
        { key: 'codec', label: szT('col_codec') },
        { key: 'size', label: szT('col_size') },
        { key: 'container', label: szT('col_container') },
        { key: '', label: '' }
      ]
      : [
        { key: 'id', label: 'ID' },
        { key: 'quality', label: szT('col_quality') },
        { key: 'codec', label: szT('col_codec') },
        { key: 'size', label: szT('col_size') },
        { key: 'container', label: szT('col_container') },
        { key: '', label: '' }
      ];

    const tableHead = document.getElementById('dlAdvTableHead');
    const tableBody = document.getElementById('dlAdvTableBody');

    const sortPriority = { 'av01': 4, 'vp9': 3, 'avc': 2 };
    const parseResolution = (q) => {
      if (!q) return 0;
      const match = q.match(/(\d+)/);
      return match ? parseInt(match[1]) : 0;
    };

    const sorted = [...formats].sort((a, b) => {
      let aVal, bVal;
      switch (advSortColumn) {
        case 'id':
          aVal = parseInt(a.format_id) || 0;
          bVal = parseInt(b.format_id) || 0;
          break;
        case 'quality':
          aVal = isVideo ? parseResolution(a.quality_label) : (a.abr || 0);
          bVal = isVideo ? parseResolution(b.quality_label) : (b.abr || 0);
          if (isVideo && aVal === bVal) {
            aVal = sortPriority[a.vcodec] || 0;
            bVal = sortPriority[b.vcodec] || 0;
          }
          break;
        case 'fps':
          aVal = a.fps || 0;
          bVal = b.fps || 0;
          break;
        case 'bitrate':
          aVal = a.abr || 0;
          bVal = b.abr || 0;
          break;
        case 'codec':
          aVal = a.vcodec || a.acodec || '';
          bVal = b.vcodec || b.acodec || '';
          break;
        case 'size':
          aVal = a.filesize || 0;
          bVal = b.filesize || 0;
          break;
        case 'container':
          aVal = a.ext || '';
          bVal = b.ext || '';
          break;
        default:
          aVal = 0; bVal = 0;
      }
      if (typeof aVal === 'string') {
        return advSortDirection === 'asc' ? aVal.localeCompare(bVal) : bVal.localeCompare(aVal);
      }
      return advSortDirection === 'asc' ? aVal - bVal : bVal - aVal;
    });

    tableHead.innerHTML = `<tr>${cols.map(c => c.key ? `<th class="dl-adv-sortable" data-col="${c.key}">${c.label} ${advSortColumn === c.key ? (advSortDirection === 'asc' ? '↑' : '↓') : ''}</th>` : '<th></th>').join('')}</tr>`;

    tableHead.querySelectorAll('th.dl-adv-sortable').forEach(th => {
      th.addEventListener('click', () => {
        const col = th.dataset.col;
        if (advSortColumn === col) {
          advSortDirection = advSortDirection === 'asc' ? 'desc' : 'asc';
        } else {
          advSortColumn = col;
          advSortDirection = 'desc';
        }
        renderAdvancedTable(window._dlFullData);
      });
    });

    const formatBytesAdv = (bytes) => {
      if (bytes === 0) return '-';
      const k = 1024;
      const sizes = ['B', 'KB', 'MB', 'GB'];
      const i = Math.floor(Math.log(bytes) / Math.log(k));
      return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
    };

    tableBody.innerHTML = sorted.map(f => {
      const isAv1 = f.vcodec?.startsWith('av01');
      const isVp9 = f.vcodec?.startsWith('vp9');
      const isAvc = f.vcodec?.startsWith('avc');
      const isOpus = f.acodec?.startsWith('opus');
      const codecClass = isVideo
        ? (isAv1 ? 'badge-av1' : isVp9 ? 'badge-vp9' : isAvc ? 'badge-avc' : '')
        : (isOpus ? 'badge-opus' : '');
      const codecText = f.vcodec || f.acodec || '-';
      const hdrBadge = f.hdr === 'HDR' ? '<span class="badge badge-hdr">HDR</span>' : '';
      const cleanQuality = f.quality_label ? f.quality_label.replace(/\s*\d+fps$/i, '').replace(/p\d+$/i, 'p') : '-';
      const fpsDisplay = isVideo ? (f.fps ? f.fps + 'fps' : '-') : '';

      const hasAudioBadge = isVideo ? (f.has_audio
        ? `<span class="badge badge-audio">${szT('merged_badge')}</span>`
        : `<select class="audio-select" data-videoid="${videoId}" data-videofid="${f.format_id}" data-videosize="${f.filesize || 0}">
           </select>`)
        : '';

      return `
        <tr>
          <td class="col-id">${f.format_id}</td>
          <td class="col-quality">${cleanQuality}${hdrBadge}</td>
          ${isVideo ? `
          <td class="col-fps">${fpsDisplay}</td>
          <td>${hasAudioBadge}</td>
          ` : ''}
          <td><span class="badge ${codecClass}">${codecText}</span></td>
          <td class="col-size">${f.filesize ? (isVideo ? `<span class="size-original">${formatBytesAdv(f.filesize)}</span><span class="size-final"></span>` : formatBytesAdv(f.filesize)) : '-'}</td>
          <td class="col-container">${f.ext?.toUpperCase() || '-'}</td>
          <td>
            <button class="dl-adv-dl-btn" data-id="${f.format_id}" data-ext="${f.ext}" data-label="${f.quality_label || 'audio'}">
              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
            </button>
          </td>
        </tr>
      `;
    }).join('');

    tableBody.querySelectorAll('.dl-adv-dl-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const formatId = btn.dataset.id;
        const ext = btn.dataset.ext;
        const label = btn.dataset.label;
        const safeTitle = saveZoneSafeTitle(videoTitle);
        const filename = `${safeTitle} - ${label}.${ext}`;

        // Check if file exists first
        try {
          const checkRes = await apiFetch(`/check_file_exists?filename=${encodeURIComponent(filename)}`);
          const checkData = await checkRes.json();

          if (checkData.exists) {
            const proceed = await showConfirmDialog(
              szT('file_exists_msg').replace('{name}', filename).replace('{new}', checkData.new_filename),
              szT('download_anyway'), szT('cancel')
            );
            if (!proceed) return;
          }
        } catch (e) {
          // Server might not be running, proceed anyway
        }

        chrome.runtime.sendMessage(linkModeUrl ? {
          type: 'DOWNLOAD_LINK',
          url: linkModeUrl,
          formatId: formatId,
          title: `${label}.${ext}`,
          filename: filename
        } : {
          type: 'DOWNLOAD_VIDEO',
          videoId: videoId,
          formatId: formatId,
          title: `${label}.${ext}`,
          filename: filename
        }, (response) => {
          if (!response || response.success === false) {
            if (response?.engineOffline) {
              setEngineConnectivity(false, { notify: true });
            } else if (response?.error === 'ADULT_BLOCKED') {
              showToast(szT('err_link_adult'), 'error', 4500);
            } else {
              showToast(szT('dl_start_failed'), 'error', 4000);
            }
            return;
          }

          if (response.status === 'already_queued') {
            showToast(szT('already_queued'));
          } else if (response.status === 'already_exists') {
            showToast(szT('already_downloaded'));
          } else if (response.renamed_old) {
            showToast(szT('renamed_old'));
	          } else {
	            btn.textContent = '✓';
	            btn.style.background = 'var(--accent-success)';
	            startDownloadsPolling({ immediate: true, optimisticActive: true });
	          }
	        });
	      });
	    });

    // Populate audio dropdowns
    const audioSelects = tableBody.querySelectorAll('.audio-select');
    audioSelects.forEach(select => {
      const videoFid = select.dataset.videofid;
      const videoSize = parseInt(select.dataset.videosize) || 0;

      // Sort audio formats by bitrate (best first)
      const sortedAudio = [...audioFormats].sort((a, b) => (b.abr || 0) - (a.abr || 0));

      // First option: bestaudio keyword (display as "best audio")
      const bestOption = document.createElement('option');
      bestOption.value = 'bestaudio';
      bestOption.textContent = szT('best_audio');
      bestOption.dataset.size = sortedAudio[0]?.filesize || 0;
      select.appendChild(bestOption);

      // Add all audio formats after bestaudio
      sortedAudio.forEach((audio, index) => {
        const option = document.createElement('option');
        option.value = audio.format_id;
        option.textContent = audio.abr ? audio.abr + 'kbps' : audio.quality_label || 'audio';
        option.dataset.size = audio.filesize || 0;
        select.appendChild(option);
      });
    });

    // Handle audio selection
    tableBody.querySelectorAll('.audio-select').forEach(select => {
      // Trigger initial calculation with bestaudio
      const videoSize = parseInt(select.dataset.videosize) || 0;
      const sizeFinalSpan = select.closest('tr').querySelector('.size-final');
      const downloadBtn = select.closest('tr').querySelector('.dl-adv-dl-btn');

      const selectedOption = select.options[select.selectedIndex];
      const audioSize = parseInt(selectedOption.dataset.size) || 0;
      const totalSize = videoSize + audioSize;
      if (sizeFinalSpan) {
        sizeFinalSpan.textContent = formatBytesAdv(totalSize);
        sizeFinalSpan.style.color = 'var(--accent-success)';
      }
      if (downloadBtn) downloadBtn.dataset.id = `${select.dataset.videofid}+bestaudio`;

      select.addEventListener('change', function () {
        const videoSize = parseInt(this.dataset.videosize) || 0;
        const sizeFinalSpan = this.closest('tr').querySelector('.size-final');
        const downloadBtn = this.closest('tr').querySelector('.dl-adv-dl-btn');
        const selectedOption = this.options[this.selectedIndex];

        const audioSize = parseInt(selectedOption.dataset.size) || 0;
        const totalSize = videoSize + audioSize;
        if (sizeFinalSpan) {
          sizeFinalSpan.textContent = formatBytesAdv(totalSize);
          sizeFinalSpan.style.color = 'var(--accent-success)';
        }

        // Update download button with merged format
        if (downloadBtn) downloadBtn.dataset.id = `${this.dataset.videofid}+${this.value}`;
      });
    });
  }

  // Advanced sub-tab switching
  const dlAdvTabVideo = document.getElementById('dlAdvTabVideo');
  const dlAdvTabAudio = document.getElementById('dlAdvTabAudio');

  if (dlAdvTabVideo) {
    dlAdvTabVideo.addEventListener('click', () => {
      advSubTab = 'video';
      dlAdvTabAudio?.classList.remove('active');
      dlAdvTabVideo.classList.add('active');
      advSortColumn = 'quality';
      advSortDirection = 'desc';
      renderAdvancedTable(window._dlFullData);
    });
  }

  if (dlAdvTabAudio) {
    dlAdvTabAudio.addEventListener('click', () => {
      advSubTab = 'audio';
      dlAdvTabVideo?.classList.remove('active');
      dlAdvTabAudio.classList.add('active');
      advSortColumn = 'quality';
      advSortDirection = 'desc';
      renderAdvancedTable(window._dlFullData);
    });
  }

  // Auto-open download panel if triggered from miniplayer
  chrome.storage.local.get('openDownloadPanel', (result) => {
    if (result.openDownloadPanel) {
      savePrefs({ openDownloadPanel: false });
      const downloadBtn = document.getElementById('downloadBtn');
      const downloadPanel = document.getElementById('downloadPanel');
      if (downloadBtn && downloadPanel) {
        downloadBtn.click();
        downloadPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        downloadBtn.style.boxShadow = '0 0 0 2px var(--accent-primary)';
        setTimeout(() => { downloadBtn.style.boxShadow = ''; }, 2000);
      }
    }
  });
  } catch (error) {
    try { _console.error('[SaveZone] popup failed to initialise', error); } catch (_) {}
    setEngineConnectivity(false, { notify: true });
  }
});
