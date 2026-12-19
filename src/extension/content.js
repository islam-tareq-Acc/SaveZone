(function () {
  'use strict';

  const DEBUG = false;
  const _console = console;
  function debugLog(...args) {
    if (DEBUG) _console.log(...args);
  }

  // player_support.js owns the media command sequencing: a play() promise that a
  // newer pause/play/load has overtaken is stale, and its AbortError is expected
  // noise rather than an uncaught error in the console.
  const PS = (typeof SaveZonePlayerSupport !== 'undefined') ? SaveZonePlayerSupport : null;
  const mediaControl = PS ? PS.createMediaControl(debugLog) : null;
  function playMedia(el, reason) {
    if (mediaControl) return mediaControl.play(el, reason);
    if (!el || typeof el.play !== 'function') return Promise.resolve('no-element');
    try {
      const promise = el.play();
      return (promise && typeof promise.then === 'function') ? promise.then(() => 'played', (e) => { throw e; }) : Promise.resolve('played');
    } catch (e) {
      return Promise.reject(e);
    }
  }
  function pauseMedia(el, reason) {
    if (mediaControl) return mediaControl.pause(el, reason);
    try { if (el) el.pause(); } catch (e) { /* ignore */ }
  }

  // YouTube enforces Trusted Types CSP: raw innerHTML assignments from content
  // scripts throw "requires 'TrustedHTML'". Route them through a policy when
  // the platform requires one; fall back to plain assignment otherwise.
  let savezoneHTMLPolicy = null;
  try {
    if (typeof trustedTypes !== 'undefined' && trustedTypes.createPolicy) {
      savezoneHTMLPolicy = trustedTypes.createPolicy('savezone-html', { createHTML: (s) => s });
    }
  } catch (e) {
    debugLog('Trusted Types policy unavailable:', e);
  }

  function setHTML(el, html) {
    if (!el) return;
    if (savezoneHTMLPolicy) {
      el.innerHTML = savezoneHTMLPolicy.createHTML(html);
    } else {
      el.innerHTML = html;
    }
  }

let currentVideoId = null;
let preferredAudioLang = null;
  let audioElement = null;
  const root_RA = (typeof SaveZoneRemoteAudio !== 'undefined') ? SaveZoneRemoteAudio : null;
  // Play audio from the extension's offscreen page first; fall back to a page-level
  // <audio> element if that is unavailable or fails before the audio loads.
  let useRemoteAudio = !!root_RA;
  let remoteFallbackTried = false;
  let playerContainer = null;
  let isEnabled = true;
  let lastHeartbeatTime = 0;
  let currentAudioInfo = null;
  // Tracks the latest audio playback position for handoff to native video and vice versa
  let lastKnownAudioTime = 0;
  // Set before calling processCurrentVideo() when we want audio to start at a specific time
  let pendingResumeTime = 0;
  // Captures the best-known resume time for native fallback during the most recent
  // same-tab transition attempt (used by "Watch Video Instead" error recovery).
  let lastTransitionResumeTime = 0;
  // Miniplayer drag position variables
  let xOffset = 0;
  let yOffset = 0;
  let initialX = 0;
  let initialY = 0;

  // Retry tracking for bad internet handling
  const MAX_RETRIES = 5;
  const BASE_RETRY_DELAY = 2000;
  let streamRetryCount = 0;
  let reconnectAttempts = 0;
  const MAX_RECONNECT_ATTEMPTS = 5;
  const API_BASE = 'http://127.0.0.1:18743';
  const API_AUTH_TOKEN = 'savezone-local-2026';
  const IS_WINDOWS_PLATFORM = /win/i.test(String(navigator.platform || ''));

  const SESSION_STATUS = {
    DETECTING: 'detecting',
    LOADING_STREAM: 'loading-stream',
    LOADING_AUDIO: 'loading-audio',
    READY: 'ready',
    PLAYING: 'playing',
    ERROR: 'error',
    RELEASED: 'released'
  };

  const SESSION_STREAM_STATE = {
    IDLE: 'idle',
    IN_FLIGHT: 'in-flight',
    RESOLVED: 'resolved',
    ABORTED: 'aborted',
    FAILED: 'failed'
  };

  const SESSION_TRIGGER = {
    INITIAL_LOAD: 'initial-load',
    REFRESH: 'refresh',
    SIDEBAR: 'sidebar',
    AUTOPLAY: 'autoplay',
    HISTORY: 'history',
    MANUAL_RETRY: 'manual-retry'
  };

  let activeSession = null;
  let loadingVideoId = null;
  // Set by the refresh button: the next stream request asks the engine for a
  // fresh resolve (refresh=1) instead of a cached URL.
  let freshResolveRequested = false;
  let lastUserFacingError = null;
  let audioPlayInitiated = false;
  let navigationRequestToken = 0;
  let pendingNavigationRetry = null;
  let streamRequestController = null;
  let lastPersistedUserVolume = null;
  let lastNativeVolumeIntentAt = 0;

  function abortActiveStreamRequest() {
    if (activeSession?.requestController) {
      activeSession.requestController.abort();
      activeSession.requestController = null;
    }
    streamRequestController = null;
  }

  function createSession(videoId, trigger = SESSION_TRIGGER.SIDEBAR) {
    const sessionId = ++navigationRequestToken;
    activeSession = {
      sessionId,
      videoId,
      trigger,
      status: SESSION_STATUS.DETECTING,
      requestedAt: Date.now(),
      resumeTime: 0,
      streamRequestState: SESSION_STREAM_STATE.IDLE,
      reconnectAttempts: 0,
      startupError: null,
      requestController: null,
      uiState: {
        overlayVisible: false,
        miniPlayerVisible: false,
        nativeButtonsVisible: false,
        boundVideoId: videoId,
        errorVisible: false
      }
    };
    debugLog(`[SaveZone:Session:${sessionId}] Created | videoId=${videoId} | trigger=${trigger}`);
    return activeSession;
  }

  function updateSessionStatus(status) {
    if (!activeSession) return;
    const prev = activeSession.status;
    activeSession.status = status;
    debugLog(`[SaveZone:Session:${activeSession.sessionId}] Status: ${prev} -> ${status}`);
  }

  function setSessionStreamState(state) {
    if (!activeSession) return;
    activeSession.streamRequestState = state;
  }

  function releaseSession(reason = 'superseded') {
    if (!activeSession) return;
    const releasedSession = activeSession;
    debugLog(`[SaveZone:Session:${releasedSession.sessionId}] Released | reason=${reason} | status=${releasedSession.status}`);
    // Abort any pending stream request for this session
    if (releasedSession.requestController) {
      releasedSession.requestController.abort();
      releasedSession.requestController = null;
    }
    activeSession = null;
    return releasedSession;
  }

  function ensureSessionForVideo(videoId, trigger = SESSION_TRIGGER.MANUAL_RETRY) {
    if (!videoId) return null;
    if (activeSession && activeSession.videoId === videoId) {
      return activeSession;
    }
    clearPendingNavigationRetry();
    releaseSession('session-bootstrap');
    loadingVideoId = videoId;
    const session = createSession(videoId, trigger);
    updateSessionStatus(SESSION_STATUS.LOADING_STREAM);
    return session;
  }

  function logSessionError(reason, title, message, hint) {
    if (!activeSession) return;
    activeSession.startupError = {
      reason,
      title,
      message,
      hint,
      enteredAt: Date.now()
    };
    debugLog(`[SaveZone:Session:${activeSession.sessionId}] Error | reason=${reason} | title=${title}`);
  }

  function logRecoveryAction(action) {
    if (!activeSession) return;
    debugLog(`[SaveZone:Session:${activeSession.sessionId}] Recovery action: ${action}`);
  }

  function releaseAudioElement(el) {
    if (!el) return;
    pauseMedia(el, 'release');
    try {
      // removeAttribute + load() is the spec-recommended teardown: unlike
      // setting src='' it does NOT fire a phantom MEDIA_ELEMENT_ERROR.
      el.removeAttribute('src');
      el.dataset.currentUrl = '';
      if (typeof el.load === 'function') el.load();
    } catch (e) {
      // ignore
    }
  }

  function handleStateChange(enabled) {
    debugLog('[CONTENT] Applying state change:', enabled);
    isEnabled = enabled;

    // Update power UI (miniplayer)
    if (typeof window._updateMiniplayerPower === 'function') {
      window._updateMiniplayerPower(isEnabled);
    }
    // Update native bar UI
    if (typeof window._updateNativeToggle === 'function') {
      window._updateNativeToggle(isEnabled);
    }

    if (isEnabled) {
      // Force process to detect current video (may be new URL after toggle off/on)
      const videoId = getVideoId();
      if (videoId) {
        ensureSessionForVideo(videoId, SESSION_TRIGGER.MANUAL_RETRY);
      }
      // Keep extension volume aligned with current native video volume at toggle-on time.
      syncVolumeFromNativeVideo(true);
      // Sync playback speed from native video so audio player matches.
      syncPlaybackSpeedFromNativeVideo(true);

      // Read currentTime BEFORE applyAggressiveBlock() pauses the native video.
      // Only proceed with audio-mode logic if we have a video on the page.
      if (videoId) {
        const nativePlayer = document.querySelector('video');
        const resumeTime = nativePlayer ? nativePlayer.currentTime : 0;

        applyAggressiveBlock(); // pauses native video

        if (currentAudioInfo && audioElement && audioElement.dataset.currentUrl && audioElement.src) {
          // Audio is already loaded — seek and play from native video position
          audioElement.currentTime = resumeTime;
          playMedia(audioElement, 'toggle-on-cached-url').then((outcome) => {
            // A newer play/pause/load owns the element now: this intent is stale.
            if (outcome !== 'played') return;
            // Playback started successfully with cached URL
            lastHeartbeatTime = resumeTime;
            lastKnownAudioTime = resumeTime;
            updatePlayerUI(currentAudioInfo);
            updatePlayIcon(true);
            safeSend({
              type: 'SET_AUDIO',
              audioUrl: currentAudioInfo.url,
              videoId: currentVideoId,
              title: currentAudioInfo.title,
              artist: currentAudioInfo.artist,
              duration: currentAudioInfo.duration,
              bitrate: currentAudioInfo.bitrate,
              formats: currentAudioInfo.formats,
              currentFormatId: currentAudioInfo.currentFormatId,
              audioLanguages: currentAudioInfo.audioLanguages || []
            });
          }).catch(e => {
            // AbortError never reaches here (playMedia reports it as an outcome).
            // Only a real decode/source error means the cached URL is dead.
            debugLog('Cached URL failed, fetching fresh stream:', e.name);
            audioElement.removeAttribute('src');
            audioElement.dataset.currentUrl = '';
            pendingResumeTime = resumeTime;
            processCurrentVideo(true, getVideoId());
          });
        } else {
          // No cached audio — fetch fresh. Store resumeTime so processCurrentVideo picks it up.
          pendingResumeTime = resumeTime;
          processCurrentVideo(true, videoId);
        }
      }
    } else {
      invalidateNavigationRequest();
      // Scenario 1: Extension turned OFF.
      // Use lastKnownAudioTime (updated by timeupdate) as primary — it's immune
      // to audioElement.currentTime getting corrupted by source reloads.
      const resumeTime = lastKnownAudioTime > 0
        ? lastKnownAudioTime
        : (audioElement ? audioElement.currentTime : 0);

      // Restore volume to native YouTube video before turning off
      const savedVol = audioElement ? audioElement.volume : 1;
      const savedMuted = audioElement ? audioElement.muted : false;
      // Restore playback speed to native YouTube video before turning off
      const savedSpeed = playbackSpeed;
      if (audioElement) {
        pauseMedia(audioElement, 'toggle-off');
        // Do NOT clear src yet, keep it for instant resumption
      }

      if (playerContainer) playerContainer.style.display = 'none';

      // Remove block and seek native player to exact audio position
      removeAggressiveBlock(resumeTime);

      // Unregister this tab from active audio tabs
      safeSend({ type: 'UNREGISTER_AUDIO_TAB' });

      // Restore volume to native video and sync YouTube's own volume UI.
      // Re-apply shortly after resume because YouTube can overwrite UI state during playVideo().
      const restoreStartedAt = Date.now();
      const reapplyNativeVolumeIfNeeded = () => {
        if (isEnabled) return;
        if (hasRecentNativeVolumeIntent(restoreStartedAt)) return;
        if (isNativeVolumeStateSynced(savedVol, savedMuted)) return;
        setNativePlayerVolumeState(savedVol, savedMuted);
      };
      setNativePlayerVolumeState(savedVol, savedMuted);
      setTimeout(reapplyNativeVolumeIfNeeded, 120);
      setTimeout(reapplyNativeVolumeIfNeeded, 400);
      // Restore playback speed to native YouTube video.
      setNativePlayerPlaybackRate(savedSpeed);
      setTimeout(() => { if (!isEnabled) setNativePlayerPlaybackRate(savedSpeed); }, 120);
      setTimeout(() => { if (!isEnabled) setNativePlayerPlaybackRate(savedSpeed); }, 400);
    }
  }

  function applyAudioModeState(enabled, source = 'unknown') {
    const nextState = Boolean(enabled);
    debugLog(`[CONTENT] applyAudioModeState source=${source} enabled=${nextState}`);
    sessionStorage.setItem('ytap_enabled', String(nextState));
    handleStateChange(nextState);
    if (typeof window._updateNativeToggle === 'function') {
      window._updateNativeToggle(nextState);
    }
    safeSend({ type: 'STATE_CHANGED', enabled: nextState, source });
    return nextState;
  }

  let isEnabledResolved = false;
  let isLoading = false;
  let playbackSpeed = 1;

  // Silently send message, ignore extension context invalidated errors
  // (happens when extension is reloaded while old content scripts are still active)
  // A content script only runs once per document. If it is starting, whatever
  // this tab was playing belonged to a document that is gone (reload, return
  // from another site), so the tab's offscreen audio is torn down first.
  function resetTabAudio(reason) {
    debugLog('[SaveZone] Resetting tab audio:', reason);
    return safeSend({ type: 'RESET_TAB_AUDIO', reason });
  }

  window.addEventListener('pagehide', () => {
    if (audioElement) releaseAudioElement(audioElement);
    resetTabAudio('pagehide');
  });
  window.addEventListener('beforeunload', () => {
    resetTabAudio('beforeunload');
  });
  resetTabAudio('content-start');

  function safeSend(msg) {
    try {
      // In MV3, this returns a Promise. In some environments it might return undefined.
      const p = chrome.runtime.sendMessage(msg);
      if (p && typeof p.catch === 'function') {
        return p;
      }
      return Promise.resolve();
    } catch (e) {
      /* context invalidated or other synchronous error */
      return Promise.resolve();
    }
  }

  // A settings write can reject (quota, or the extension reloaded under the
  // page). Left alone it surfaces as an uncaught promise in the console.
  function persistSetting(items) {
    try {
      if (!chrome.runtime?.id) return Promise.resolve();
      const pending = chrome.storage.local.set(items);
      if (pending && typeof pending.catch === 'function') {
        pending.catch((error) => debugLog('[SaveZone] could not save a setting', error));
      }
      return pending;
    } catch (error) {
      debugLog('[SaveZone] could not save a setting', error);
      return Promise.resolve();
    }
  }

  // chrome.* throws "Extension context invalidated" once the extension is
  // reloaded or updated while this tab stays open: the old content script
  // keeps running against a dead context, and every storage read raised an
  // uncaught error in the page console (restoreRTL was the one users saw).
  // Reads go through here so a stale context is a silent no-op instead.
  function hasExtensionContext() {
    try {
      return Boolean(chrome && chrome.runtime && chrome.runtime.id);
    } catch (error) {
      return false;
    }
  }

  function safeStorageGet(keys, callback) {
    if (!hasExtensionContext()) return;
    try {
      chrome.storage.local.get(keys, (result) => {
        if (!hasExtensionContext() || runtimeLastError()) return;
        try {
          callback(result || {});
        } catch (error) {
          debugLog('[SaveZone] storage callback failed', error && error.name);
        }
      });
    } catch (error) {
      /* the context died between the check and the call */
    }
  }

  // Reading the runtime's last error needs a live runtime, and a missing
  // runtime must never be read as "this request failed": a response that
  // arrived is still a response.
  function runtimeLastError() {
    try {
      return (chrome.runtime && chrome.runtime.lastError) || null;
    } catch (error) {
      return { message: 'Extension context invalidated' };
    }
  }

  // Registering a listener on a dead context throws as well, and there is no
  // second chance to register it, so it is guarded in one place.
  function safeAddListener(target, handler) {
    if (!hasExtensionContext() || !target || typeof target.addListener !== 'function') return;
    try {
      target.addListener(handler);
    } catch (error) {
      debugLog('[SaveZone] listener could not be registered', error && error.name);
    }
  }

  // The promise form of safeStorageGet. A dead context answers {} instead of
  // never settling, so a load can still finish and report what went wrong.
  function safeStorageGetAsync(keys) {
    if (!hasExtensionContext()) return Promise.resolve({});
    return new Promise((resolve) => {
      let done = false;
      const finish = (value) => {
        if (done) return;
        done = true;
        resolve(value || {});
      };
      safeStorageGet(keys, finish);
      setTimeout(() => finish({}), 2000);
    });
  }

  function persistUserVolume(volumePercent) {
    if (!chrome.runtime?.id) return;
    const normalized = Math.max(0, Math.min(100, Math.round(Number(volumePercent) || 0)));
    if (lastPersistedUserVolume === normalized) return;
    lastPersistedUserVolume = normalized;
    persistSetting({ userVolume: normalized });
  }

  function apiFetch(path, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set('X-SaveZone-Auth', API_AUTH_TOKEN);
    return fetch(`${API_BASE}${path}`, { ...options, headers });
  }

  // Fetch engine JSON through the background service worker. Page-context
  // fetches to http://127.0.0.1 can be blocked by Brave's local-network /
  // mixed-content policies ("Unsafe attempt to load URL"); the extension
  // context (with host_permissions) is exempt.
  function engineFetchViaBackground(path, timeoutMs = 61000) {
    return new Promise((resolve, reject) => {
      let settled = false;
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        const err = new Error('Engine fetch timed out');
        err.name = 'AbortError';
        reject(err);
      }, timeoutMs);

      try {
        chrome.runtime.sendMessage({ type: 'ENGINE_FETCH', path }, (response) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          const lastError = runtimeLastError();
          if (lastError || !response) {
            reject(new TypeError((lastError && lastError.message) || 'Engine fetch failed'));
            return;
          }
          if (response.status === 0 || response.engineOffline) {
            reject(new TypeError(response.error || 'Local engine is unreachable'));
            return;
          }
          resolve({
            ok: response.ok,
            status: response.status,
            headers: {
              get: (h) => (String(h).toLowerCase() === 'content-type' ? response.contentType : null)
            },
            text: async () => response.body || '',
            json: async () => JSON.parse(response.body || 'null')
          });
        });
      } catch (e) {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(e);
        }
      }
    });
  }

  // ── Sleep timer ──
  const SLEEP_FADE_MS = 6000;
  let sleepTimerId = null;
  let sleepEndsAt = 0;
  let sleepEndOfTrack = false;
  let sleepValue = 'off';

  function setSleepLabel(text) {
    const el = document.getElementById('yt-sleep-left');
    if (el) el.textContent = text || '';
  }

  function formatSleepLeft(ms) {
    const total = Math.max(0, Math.ceil(ms / 1000));
    return Math.floor(total / 60) + ':' + String(total % 60).padStart(2, '0');
  }

  function clearSleepTimer() {
    if (sleepTimerId) {
      clearInterval(sleepTimerId);
      sleepTimerId = null;
    }
    sleepEndsAt = 0;
    sleepEndOfTrack = false;
    sleepValue = 'off';
    const select = document.getElementById('yt-sleep');
    if (select) select.value = 'off';
  }

  function finishSleep(el, startVolume) {
    pauseMedia(audioElement, 'sleep-timer');
    const nativePlayer = document.querySelector('video');
    if (nativePlayer && !nativePlayer.paused) pauseMedia(nativePlayer, 'sleep-timer');
    try { if (el) el.volume = startVolume; } catch (e) { /* ignore */ }
    clearSleepTimer();
    setSleepLabel('Timer ended');
    setTimeout(() => { if (!sleepTimerId && !sleepEndOfTrack) setSleepLabel(''); }, 8000);
  }

  function fireSleepTimer() {
    const el = audioElement;
    const startVolume = el ? el.volume : 1;
    if (!el || el.paused) {
      finishSleep(el, startVolume);
      return;
    }
    setSleepLabel('Fading out');
    const steps = 12;
    let step = 0;
    const fade = setInterval(() => {
      step += 1;
      try { el.volume = Math.max(0, startVolume * (1 - step / steps)); } catch (e) { /* ignore */ }
      if (step >= steps) {
        clearInterval(fade);
        finishSleep(el, startVolume);
      }
    }, SLEEP_FADE_MS / steps);
  }

  function setSleepTimer(value) {
    clearSleepTimer();
    if (!value || value === 'off') {
      setSleepLabel('');
      return;
    }
    sleepValue = value;
    const select = document.getElementById('yt-sleep');
    if (select) select.value = value;
    if (value === 'end') {
      sleepEndOfTrack = true;
      setSleepLabel('at end');
      return;
    }
    const minutes = parseFloat(value);
    if (!(minutes > 0)) {
      clearSleepTimer();
      return;
    }
    sleepEndsAt = Date.now() + minutes * 60000;
    setSleepLabel(formatSleepLeft(minutes * 60000));
    sleepTimerId = setInterval(() => {
      const left = sleepEndsAt - Date.now();
      if (left <= 0) {
        clearInterval(sleepTimerId);
        sleepTimerId = null;
        fireSleepTimer();
        return;
      }
      setSleepLabel(formatSleepLeft(left));
    }, 500);
  }

  function onVideoEndedForSleep() {
    if (!sleepEndOfTrack) return;
    clearSleepTimer();
    setSleepLabel('Timer ended');
    setTimeout(() => { if (!sleepTimerId && !sleepEndOfTrack) setSleepLabel(''); }, 8000);
  }

  // ── Captions in the mini player and over the audio-only overlay ──
  let captionsOn = false;
  let captionCues = [];
  let captionVideoId = null;
  let lastCaptionText = null;

  function ensureOverlayCaption() {
    const overlay = document.getElementById('yt-audio-overlay');
    if (!overlay) return null;
    let box = document.getElementById('yt-audio-caption');
    if (!box) {
      box = document.createElement('div');
      box.id = 'yt-audio-caption';
      box.setAttribute('dir', 'auto');
      box.style.cssText = 'position:absolute;left:8%;right:8%;bottom:9%;text-align:center;color:#fff;' +
        'font:600 22px/1.4 system-ui,Segoe UI,Tahoma,sans-serif;text-shadow:0 1px 4px #000,0 0 8px #000;' +
        'pointer-events:none;z-index:5;';
      overlay.appendChild(box);
    }
    return box;
  }

  function renderCaption(text, isStatus = false) {
    const mini = document.getElementById('yt-caption');
    if (mini) {
      mini.textContent = text || '';
      mini.style.display = captionsOn && text ? 'block' : 'none';
    }
    const big = captionsOn && !isStatus && text ? ensureOverlayCaption() : document.getElementById('yt-audio-caption');
    if (big) big.textContent = captionsOn && !isStatus ? (text || '') : '';
  }

  function syncCaptionButton() {
    const button = document.getElementById('yt-cc');
    if (button) button.setAttribute('aria-pressed', captionsOn ? 'true' : 'false');
  }

  function cueAt(time) {
    let lo = 0;
    let hi = captionCues.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const cue = captionCues[mid];
      if (time < cue.start) hi = mid - 1;
      else if (time >= cue.end) lo = mid + 1;
      else return cue;
    }
    return null;
  }

  function updateCaption(time) {
    if (!captionsOn || !captionCues.length) return;
    const cue = cueAt(time);
    const text = cue ? cue.text : '';
    if (text !== lastCaptionText) {
      lastCaptionText = text;
      renderCaption(text);
    }
  }

  async function loadCaptions(videoId) {
    if (!videoId) return;
    captionVideoId = videoId;
    captionCues = [];
    lastCaptionText = null;
    renderCaption('Loading captions…', true);
    try {
      const res = await engineFetchViaBackground('/subtitles/' + encodeURIComponent(videoId), 40000);
      if (captionVideoId !== videoId) return;
      if (!res.ok) {
        let detail = '';
        try { detail = (await res.json()).detail || ''; } catch (e) { /* ignore */ }
        // A code means nothing in a caption bar; a cleaned sentence is readable.
        const captionReason = engineFailureCode(detail) ? '' : cleanEngineSentence(detail);
        renderCaption(captionReason || 'No captions available for this video', true);
        return;
      }
      const data = await res.json();
      if (captionVideoId !== videoId) return;
      captionCues = Array.isArray(data.cues) ? data.cues : [];
      lastCaptionText = null;
      renderCaption('', true);
      if (audioElement) updateCaption(audioElement.currentTime);
    } catch (e) {
      if (captionVideoId === videoId) renderCaption('Could not load captions', true);
    }
  }

  function setCaptionsEnabled(on, persist = true) {
    captionsOn = !!on;
    syncCaptionButton();
    if (persist && chrome.runtime?.id) persistSetting({ captionsEnabled: captionsOn });
    if (captionsOn) {
      const videoId = getVideoId();
      if (videoId && (captionVideoId !== videoId || !captionCues.length)) loadCaptions(videoId);
    } else {
      renderCaption('');
    }
  }

  function onCaptionTrackChange(videoId) {
    captionVideoId = null;
    captionCues = [];
    lastCaptionText = null;
    renderCaption('');
    if (captionsOn && videoId) loadCaptions(videoId);
  }

  function wireExtras() {
    const cc = document.getElementById('yt-cc');
    if (cc) cc.addEventListener('click', () => setCaptionsEnabled(!captionsOn));
    const sleep = document.getElementById('yt-sleep');
    if (sleep) {
      sleep.value = sleepValue;
      sleep.addEventListener('change', () => setSleepTimer(sleep.value));
    }
    syncCaptionButton();
    if (sleepEndsAt) setSleepLabel(formatSleepLeft(sleepEndsAt - Date.now()));
    else if (sleepEndOfTrack) setSleepLabel('at end');
  }

  safeStorageGet('captionsEnabled', (result) => {
    captionsOn = result.captionsEnabled === true;
    syncCaptionButton();
  });

  function clearPendingNavigationRetry() {
    if (pendingNavigationRetry) {
      clearTimeout(pendingNavigationRetry);
      pendingNavigationRetry = null;
    }
  }

  function invalidateNavigationRequest() {
    releaseSession('navigation-invalidated');
    navigationRequestToken += 1;
    clearPendingNavigationRetry();
  }

  function isCurrentNavigation(token, videoId, sessionId) {
    const hasSession = !!activeSession;
    const sessionMatches = activeSession?.sessionId === sessionId;
    const tokenMatches = token === navigationRequestToken;
    const loadingMatches = loadingVideoId === videoId;
    const currentMatches = getVideoId() === videoId;
    const result = sessionMatches && tokenMatches && loadingMatches && currentMatches;

    if (!result) {
      debugLog(`[SaveZone:DEBUG] isCurrentNavigation FALSE: session=${hasSession}/${sessionMatches}, token=${tokenMatches}(${token} vs ${navigationRequestToken}), loading=${loadingMatches}(${loadingVideoId} vs ${videoId}), current=${currentMatches}(${getVideoId()} vs ${videoId})`);
    }

    if (!activeSession || activeSession.sessionId !== sessionId) {
      debugLog(`[SaveZone:DEBUG] isCurrentNavigation: no activeSession or session mismatch`);
      return false;
    }
    return token === navigationRequestToken && loadingVideoId === videoId && getVideoId() === videoId;
  }

  function cleanupNavigationArtifacts() {
    const errorOverlay = document.getElementById('yt-audio-error-overlay');
    if (errorOverlay) errorOverlay.remove();
    // Any active overlay is session-scoped; remove it when a navigation is superseded.
    removeAudioOverlay();
  }

  function setUserFacingErrorState(error) {
    lastUserFacingError = error ? { ...error } : null;
    if (lastUserFacingError) showPlayerFailure(lastUserFacingError);
  }

  // The player panel is already on screen when a stream fails. Left alone it
  // keeps saying "No track loaded / Waiting...", which reads as a hang. Put
  // the reason where he is looking, and leave the page card to cover the case
  // where the panel is closed.
  function showPlayerFailure(failure) {
    if (!failure) return;
    const container = document.getElementById('yt-audio-player-container');
    if (!container || container.style.display === 'none') return;
    const title = container.querySelector('.ytap-track-title');
    const artist = container.querySelector('.ytap-track-artist');
    if (title) title.textContent = failure.title || 'Audio mode could not start';
    if (artist) {
      // The artist line is one ellipsised row for a normal track; a failure
      // hint has to be readable in full, so it wraps for the length of it.
      artist.style.whiteSpace = 'normal';
      artist.textContent = failure.hint || failure.message || 'Press Try Again, or switch back to the video.';
    }
  }

  // The engine answers failures with a code or a plain sentence. This is the
  // only place that decides what the overlay says, so a raw HTTP body never
  // becomes the message. Mirrors the popup's mapper.
  const ENGINE_FAILURE_TEXT = {
    PAGE_STALE: {
      title: 'YouTube sent SaveZone out-of-date video data',
      message: 'YouTube answered with a player response built for an older page, and a fresh request did not fix it.',
      hint: 'Reloading the page clears it. SaveZone has already tried once on its own.',
      action: 'reload'
    },
    SIGN_IN_REQUIRED: {
      title: 'YouTube is asking to confirm this session',
      message: 'YouTube wants a signed-in session before it will hand over the audio.',
      hint: 'Open SaveZone and press "Use my browser session", then try again.'
    },
    SESSION_EXPIRED: {
      title: 'Your YouTube session has expired',
      message: 'The cookies SaveZone saved are no longer accepted.',
      hint: 'Open SaveZone and press "Use my browser session" to refresh them.'
    },
    DRM_PROTECTED: {
      title: 'This video is protected',
      message: 'YouTube serves this one with DRM, which SaveZone cannot play.',
      hint: 'Watch it in the normal player.'
    },
    AGE_RESTRICTED: {
      title: 'This video is age-restricted',
      message: 'YouTube will not release the audio for an age-restricted video, even with cookies.',
      hint: 'Watch it in the normal player.'
    },
    LIVE_STREAM: {
      title: 'This is a live broadcast',
      message: 'This build cannot save a broadcast while it is running. Once it has finished and YouTube has published the recording, it plays like any other video.',
      hint: 'Try again after the broadcast ends, or watch it live.'
    },
    PRIVATE_PLAYLIST: {
      title: 'This playlist is private',
      message: 'YouTube will not hand over a private playlist, even with a signed-in session.',
      hint: 'Watch it in the normal player, or open a public playlist.'
    },
    NO_MEDIA: {
      title: 'This page has no audio SaveZone can read',
      message: 'YouTube returned no playable audio for this video.',
      hint: 'Open a normal video, or watch this one in the player.'
    },
    RATE_LIMITED: {
      title: 'YouTube is limiting requests right now',
      message: 'Too many requests came from this connection in a short time.',
      hint: 'Wait a minute, then press Try Again.'
    },
    NO_FFMPEG: {
      title: 'The audio engine is missing a component',
      message: 'ffmpeg is not available to the engine on this machine.',
      hint: IS_WINDOWS_PLATFORM
        ? 'Run launchers/windows/SETUP_Windows.cmd again, or run launchers/windows/SAVEZONE_REPORT.cmd and share the report.'
        : 'Run ./launchers/linux/start_audio_engine.sh --doctor and share the output.'
    },
    ADULT_BLOCKED: {
      title: 'SaveZone does not play this',
      message: 'This video is blocked by the adult-content filter.',
      hint: 'Watch it in the normal player.'
    },
    EXTENSION_STALE: {
      title: 'SaveZone was reloaded',
      message: 'This tab is still running the previous copy of SaveZone, so it can no longer talk to the browser.',
      hint: 'Reloading the page reconnects it. Nothing is wrong with the engine.',
      action: 'reload'
    },
    STREAM_NO_AUDIO_DOWNLOADER: {
      title: 'SaveZone is running an older downloader',
      message: 'The engine keeps the copy of its YouTube downloader it started with. A newer one is installed but this process is still on the old one, which is what usually makes every audio format look blocked.',
      hint: IS_WINDOWS_PLATFORM
        ? 'Restart the engine: run launchers/windows/STOP_SaveZone.cmd, then launchers/windows/START_SaveZone.cmd, then reload this page.'
        : 'Restart the engine: stop it, run ./launchers/linux/run_engine.sh, then reload this page.'
    },
    STREAM_NO_AUDIO_TRACK: {
      title: 'This video has no audio track',
      message: "YouTube listed this video's formats and every one of them is video only, so there is nothing to play in audio mode.",
      hint: 'Watch it in the normal player.'
    },
    STREAM_NO_AUDIO: {
      title: 'No audio SaveZone can play',
      message: 'The engine read this video, but nothing in it could be streamed as audio. That is what YouTube answers when every audio format it offers is blocked for this connection.',
      hint: 'Try again in a moment. If it keeps happening, press "Use my browser session" in SaveZone.'
    },
    STREAM_FAILED: {
      title: 'Audio mode could not start',
      message: 'The engine reached YouTube for this video but could not prepare a stream.',
      hint: 'Try again in a moment. If it keeps happening, reload the page.'
    },
    INVALID_VIDEO_ID: {
      title: 'SaveZone could not read this video',
      message: 'The video id on this page was not one the engine accepts.',
      hint: 'Reload the page and try again.'
    },
    UNKNOWN_ERROR: {
      title: 'Audio mode could not start',
      message: 'The local engine could not prepare the audio for this video.',
      hint: 'Try again. If it keeps happening, run launchers/windows/SAVEZONE_REPORT.cmd and share the report.'
    }
  };

  function engineFailureCode(text) {
    const raw = String(text || '');
    const known = Object.keys(ENGINE_FAILURE_TEXT);
    for (let i = 0; i < known.length; i += 1) {
      if (raw.indexOf(known[i]) !== -1) return known[i];
    }
    // yt-dlp's own words, when the engine passed them through unclassified.
    if (/needs to be reloaded|reload the page|player response is stale/i.test(raw)) return 'PAGE_STALE';
    if (/confirm you.{0,3}re not a bot|sign in to confirm/i.test(raw)) return 'SIGN_IN_REQUIRED';
    if (/\bdrm\b|widevine|playready/i.test(raw)) return 'DRM_PROTECTED';
    if (/age[- ]restrict|confirm your age/i.test(raw)) return 'AGE_RESTRICTED';
    if (/is live|live event will begin|premieres in/i.test(raw)) return 'LIVE_STREAM';
    if (/http error 429|too many requests|rate.?limit/i.test(raw)) return 'RATE_LIMITED';
    if (/ffmpeg (?:is )?not (?:found|installed)/i.test(raw)) return 'NO_FFMPEG';
    return null;
  }

  // A sentence the engine sent that is safe to show: no flags, no URLs, no
  // JSON, no traceback. Anything else becomes the generic card.
  function cleanEngineSentence(text) {
    const raw = String(text || '').replace(/\x1b\[[0-9;]*m/g, '').trim();
    if (!raw) return '';
    if (/^[{[]/.test(raw)) return '';
    if (/https?:\/\/|--[a-z]|traceback|yt_dlp|yt-dlp\./i.test(raw)) return '';
    return raw.slice(0, 240);
  }

  function describeEngineFailure(status, text) {
    const code = engineFailureCode(text);
    if (code && ENGINE_FAILURE_TEXT[code]) return { ...ENGINE_FAILURE_TEXT[code], code };
    if (status === 401 || status === 403) {
      return {
        title: 'SaveZone could not connect securely',
        message: 'The local engine rejected this request before it could load audio.',
        hint: 'Reload the page or restart the local engine, then try again.'
      };
    }
    if (status >= 500) {
      return {
        title: 'The local audio engine had a problem',
        message: 'SaveZone reached the local engine, but it failed while preparing this stream.',
        hint: 'Wait a moment and try again. If it keeps happening, restart the local engine.'
      };
    }
    const sentence = cleanEngineSentence(text);
    if (sentence) {
      return {
        title: 'SaveZone could not prepare this video',
        message: sentence,
        hint: 'Try again, or switch back to normal video playback.'
      };
    }
    return {
      title: 'Audio mode could not start',
      message: 'SaveZone could not prepare the audio stream for this video.',
      hint: 'Try again, or switch back to normal video playback.'
    };
  }

  function clearUserFacingErrorState() {
    lastUserFacingError = null;
  }

  function turnOffAudioModeFromError() {
    sessionStorage.setItem('ytap_enabled', 'false');
    handleStateChange(false);
    safeSend({ type: 'STATE_CHANGED', enabled: false });
  }

  function setMiniplayerTranslate(xPos, yPos, element) {
    if (!element) return;
    element.style.transform = `translate3d(${xPos}px, ${yPos}px, 0)`;
  }

  // ── Floating player anchoring ─────────────────────────────────────────────
  // The mini player is position:fixed at the bottom-right corner and moved with
  // a translate. A translate saved for one window size pushed it off-screen on
  // another (smaller window, higher page zoom, fullscreen), so the position is
  // kept relative to the viewport and always clamped back inside it.
  const MINIPLAYER_MARGIN = 8;

  function miniplayerViewport() {
    return { width: window.innerWidth || 0, height: window.innerHeight || 0 };
  }

  // The untranslated rect is the corner the player starts from.
  function miniplayerBaseRect(el) {
    const previous = el.style.transform;
    el.style.transform = 'translate3d(0px, 0px, 0)';
    const rect = el.getBoundingClientRect();
    el.style.transform = previous || 'translate3d(0px, 0px, 0)';
    return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
  }

  function clampMiniplayerOnScreen() {
    if (!playerContainer || !PS) return;
    const delta = PS.clampDelta(playerContainer.getBoundingClientRect(), miniplayerViewport(), MINIPLAYER_MARGIN);
    if (!delta.dx && !delta.dy) return;
    xOffset += delta.dx;
    yOffset += delta.dy;
    setMiniplayerTranslate(xOffset, yOffset, playerContainer);
  }

  function restoreMiniplayerPosition(saved) {
    if (!playerContainer || !PS || !saved) return;
    const viewport = miniplayerViewport();
    let x = Number(saved.x) || 0;
    let y = Number(saved.y) || 0;
    const hasFractions = typeof saved.nx === 'number' && typeof saved.ny === 'number'
      && isFinite(saved.nx) && isFinite(saved.ny);
    if (hasFractions && viewport.width > 0 && viewport.height > 0) {
      const placed = PS.fromFractions(saved.nx, saved.ny, miniplayerBaseRect(playerContainer), viewport, MINIPLAYER_MARGIN);
      x = placed.x;
      y = placed.y;
    }
    xOffset = x;
    yOffset = y;
    initialX = x;
    initialY = y;
    setMiniplayerTranslate(xOffset, yOffset, playerContainer);
    clampMiniplayerOnScreen();
  }

  function persistMiniplayerPosition() {
    if (!playerContainer || !chrome.runtime?.id) return;
    const viewport = miniplayerViewport();
    const pos = { x: Math.round(xOffset), y: Math.round(yOffset) };
    if (PS && viewport.width > 0 && viewport.height > 0) {
      const fractions = PS.toFractions(playerContainer.getBoundingClientRect(), viewport);
      pos.nx = fractions.nx;
      pos.ny = fractions.ny;
    }
    persistSetting({ miniplayerPos: pos });
  }

  function repositionMiniplayer(reason) {
    if (!playerContainer) return;
    // Fullscreen renders only the fullscreen element's subtree, so a fixed
    // player outside it disappears; move it in and put it back on exit.
    const host = document.fullscreenElement || document.webkitFullscreenElement || null;
    const target = host || document.body;
    if (target && playerContainer.parentElement !== target) {
      target.appendChild(playerContainer);
    }
    setMiniplayerTranslate(xOffset, yOffset, playerContainer);
    clampMiniplayerOnScreen();
    if (reason === 'fullscreen') persistMiniplayerPosition();
  }

  function syncPlaybackSpeedControls() {
    // The reset button doubles as the display: its label is the speed in use.
    const speedReset = document.getElementById('yt-speed-reset');
    if (speedReset) {
      speedReset.textContent = `${playbackSpeed}x`;
    }
  }

  function applyPlaybackSpeed(speed, shouldBroadcast = true) {
    const parsedSpeed = Number(speed);
    if (!Number.isFinite(parsedSpeed) || parsedSpeed <= 0) return;
    playbackSpeed = parsedSpeed;
    if (audioElement) {
      audioElement.playbackRate = playbackSpeed;
    }
    syncPlaybackSpeedControls();
    if (shouldBroadcast) {
      safeSend({ type: 'PLAYBACK_SPEED_CHANGED', speed: playbackSpeed });
    }
  }

  // ── Focus Mode (CSS-only hide distractions) ────────────

  const FOCUS_CSS = {
    hideComments: `
      #comments, ytd-comments { display: none !important; }
      #comment-teaser { display: none !important; }
    `,
    hideSidebar: `
      #secondary, ytd-watch-next-secondary-results-renderer { display: none !important; }
      ytd-compact-movie-renderer, ytd-compact-video-renderer { display: none !important; }
    `,
    hideEndScreen: `
      .ytp-ce-element, .ytp-ce-video, .ytp-end-screen, .ytp-ce-covering-overlay, 
      .ytp-ce-covering-image, .ytp-ce-covering-playlist, .ytp-ce-covering-channel,
      .ytp-cards-teaser, .ytp-ce-video-title { display: none !important; }
    `,
    hideShorts: `
      ytd-reel-shelf-renderer, ytd-shelf-renderer[shelf-style="SHORTS"] { display: none !important; }
      ytd-rich-section-renderer:has([is-shorts]), ytd-rich-item-renderer:has([is-shorts]) { display: none !important; }
      ytd-guide-entry-renderer:has([title="Shorts"]), ytd-mini-guide-entry-renderer:has([title="Shorts"]) { display: none !important; }
      ytd-reel-shelf-renderer ~ *, [is-shorts] { display: none !important; }
    `
  };

  function applyFocusStyles(key, enabled) {
    let style = document.getElementById('yt-focus-styles');
    if (enabled) {
      if (!style) {
        style = document.createElement('style');
        style.id = 'yt-focus-styles';
        document.head.appendChild(style);
      }
      if (FOCUS_CSS[key]) {
        // Append to existing rules
        style.textContent += FOCUS_CSS[key];
      }
    } else if (style && FOCUS_CSS[key]) {
      // Remove the specific rules by rebuilding without them
      // Simplest: rebuild entire style from scratch using all currently-enabled keys
      style.textContent = '';
      safeStorageGet(Object.keys(FOCUS_CSS), (result) => {
        Object.keys(FOCUS_CSS).forEach(k => {
          if (result[k] === true) style.textContent += FOCUS_CSS[k];
        });
        if (!style.textContent) style.remove();
      });
    }
  }

  // Restore focus mode on page load
  function restoreFocusMode() {
    const focusKeys = Object.keys(FOCUS_CSS);
    safeStorageGet(focusKeys, (result) => {
      focusKeys.forEach(key => {
        if (result[key] === true) applyFocusStyles(key, true);
      });
    });
  }

  // Restore autoplay state on page load
  function restoreAutoplay() {
    // Just reads the value — actual autoplay control is in initAudioPlayer
    safeStorageGet(['autoplayEnabled'], () => { /* stored */ });
  }

  function applyRTL(enabled) {
    const rtlStyle = document.getElementById('yt-rtl-style');
    if (enabled) {
      if (!rtlStyle) {
        const style = document.createElement('style');
        style.id = 'yt-rtl-style';
        style.textContent = `
          h1 yt-formatted-string,
          #title yt-formatted-string,
          .ytd-video-primary-info-renderer yt-formatted-string,
          yt-formatted-string.style-scope.ytd-video-primary-info-renderer,
          yt-formatted-string#text.style-scope.ytd-video-primary-info-renderer {
            unicode-bidi: plaintext !important;
            text-align: start !important;
            direction: unset !important;
          }
          #channel-name a,
          #channel-name yt-formatted-string,
          #upload-info yt-formatted-string,
          #owner yt-formatted-string {
            unicode-bidi: plaintext !important;
            text-align: start !important;
          }
        `;
        document.head.appendChild(style);
      }
    } else if (rtlStyle) {
      rtlStyle.remove();
    }
  }

  function restoreRTL() {
    safeStorageGet(['rtlTitleEnabled'], (result) => {
      applyRTL(result.rtlTitleEnabled !== false);
    });
  }

  // ── Volume Sync: YouTube ↔ Extension ──────────────────

  function getPrimaryNativeVideoElement() {
    const candidates = Array.from(document.querySelectorAll('video')).filter((video) => {
      if (!video) return false;
      if (video.closest('#yt-audio-player-container')) return false;
      return true;
    });

    if (candidates.length === 0) return null;

    const scored = candidates.map((video) => {
      const rect = video.getBoundingClientRect();
      const area = Math.max(0, rect.width) * Math.max(0, rect.height);
      const style = window.getComputedStyle(video);
      const isVisible = area > 0 && style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
      const isPlaying = !video.paused && !video.ended;

      // Prefer actively playing and visible player, then larger on-screen area.
      const score = (isPlaying ? 1_000_000 : 0) + (isVisible ? 100_000 : 0) + area;
      return { video, score };
    });

    scored.sort((a, b) => b.score - a.score);
    return scored[0].video || null;
  }

  function getNativeVolumeState() {
    const moviePlayer = document.getElementById('movie_player');
    if (moviePlayer && typeof moviePlayer.getVolume === 'function') {
      const rawVolume = Number(moviePlayer.getVolume());
      if (Number.isFinite(rawVolume)) {
        const volume = Math.max(0, Math.min(100, rawVolume)) / 100;
        const muted = typeof moviePlayer.isMuted === 'function'
          ? Boolean(moviePlayer.isMuted())
          : volume === 0;
        return { volume, muted };
      }
    }

    const nativePlayer = getPrimaryNativeVideoElement();
    if (!nativePlayer) return null;
    const volume = Math.max(0, Math.min(1, Number(nativePlayer.volume) || 0));
    const muted = nativePlayer.muted || volume === 0;
    return { volume, muted };
  }

  function isNativeVolumeStateSynced(volume, muted) {
    const state = getNativeVolumeState();
    if (!state) return false;
    const targetVolume = Math.max(0, Math.min(1, Number(volume) || 0));
    const targetMuted = Boolean(muted) || targetVolume === 0;
    return state.muted === targetMuted && Math.abs(state.volume - targetVolume) < 0.02;
  }

  function hasRecentNativeVolumeIntent(sinceTs) {
    return lastNativeVolumeIntentAt >= sinceTs;
  }

  function setNativePlayerVolumeState(volume, muted) {
    const clampedVolume = Math.max(0, Math.min(1, Number(volume) || 0));
    const shouldMute = Boolean(muted) || clampedVolume === 0;

    // Apply in MAIN world so YouTube's own volume UI/slider updates reliably.
    safeSend({
      type: 'SET_NATIVE_VOLUME_UI',
      volumePercent: Math.round(clampedVolume * 100),
      muted: shouldMute
    });

    // Update YouTube player API first so its visible volume UI stays in sync.
    const moviePlayer = document.getElementById('movie_player');
    if (moviePlayer) {
      if (typeof moviePlayer.setVolume === 'function') {
        moviePlayer.setVolume(Math.round(clampedVolume * 100));
      }
      if (shouldMute && typeof moviePlayer.mute === 'function') {
        moviePlayer.mute();
      } else if (!shouldMute && typeof moviePlayer.unMute === 'function') {
        moviePlayer.unMute();
      }
    }

    // Keep raw media element aligned as a fallback for edge cases.
    const nativePlayer = getPrimaryNativeVideoElement();
    if (nativePlayer) {
      nativePlayer.volume = clampedVolume;
      nativePlayer.muted = shouldMute;
    }
  }

  function syncVolumeFromNativeVideo(notifyPopup = true) {
    const state = getNativeVolumeState();
    if (!state) return;

    const effectiveVolume = state.muted ? 0 : state.volume;
    const volumePercent = Math.round(effectiveVolume * 100);
    persistUserVolume(volumePercent);

    if (audioElement) {
      audioElement.volume = effectiveVolume;
      audioElement.muted = state.muted;
    }

    const miniVol = document.getElementById('yt-volume');
    if (miniVol) {
      miniVol.value = volumePercent;
      miniVol.style.setProperty('--vol-pct', volumePercent + '%');
    }

    const volOnIcon = document.querySelector('.ytap-volume-on-icon');
    const volOffIcon = document.querySelector('.ytap-volume-off-icon');
    if (volOnIcon) volOnIcon.style.display = state.muted ? 'none' : 'block';
    if (volOffIcon) volOffIcon.style.display = state.muted ? 'block' : 'none';

    if (notifyPopup) {
      safeSend({
        type: 'VOLUME_SYNCED_FROM_YT',
        volume: volumePercent
      });
    }
  }

  // ── Playback Speed Sync: YouTube ↔ Extension ──────────────────

  function getNativePlaybackRate() {
    const moviePlayer = document.getElementById('movie_player');
    if (moviePlayer && typeof moviePlayer.getPlaybackRate === 'function') {
      const rate = Number(moviePlayer.getPlaybackRate());
      if (Number.isFinite(rate) && rate > 0) return rate;
    }
    const nativePlayer = getPrimaryNativeVideoElement();
    if (nativePlayer && Number.isFinite(nativePlayer.playbackRate) && nativePlayer.playbackRate > 0) {
      return nativePlayer.playbackRate;
    }
    return 1;
  }

  function setNativePlayerPlaybackRate(rate) {
    const clampedRate = Number(rate);
    if (!Number.isFinite(clampedRate) || clampedRate <= 0) return;
    const moviePlayer = document.getElementById('movie_player');
    if (moviePlayer) {
      if (typeof moviePlayer.setPlaybackRate === 'function') {
        moviePlayer.setPlaybackRate(clampedRate);
      }
    }
    const nativePlayer = getPrimaryNativeVideoElement();
    if (nativePlayer) {
      nativePlayer.playbackRate = clampedRate;
    }
  }

  function syncPlaybackSpeedFromNativeVideo(notifyPopup = true) {
    const nativeRate = getNativePlaybackRate();
    if (nativeRate <= 0) return;
    applyPlaybackSpeed(nativeRate, notifyPopup);
  }

  function getEffectiveVolumePercent() {
    if (audioElement) {
      const vol = audioElement.muted ? 0 : audioElement.volume;
      return Math.round(Math.max(0, Math.min(1, Number(vol) || 0)) * 100);
    }
    const state = getNativeVolumeState();
    if (!state) return 100;
    return Math.round((state.muted ? 0 : state.volume) * 100);
  }

  // Track explicit native-volume intent while audio mode is off, so delayed restores
  // do not clobber user adjustments made right after disabling audio mode.
  document.addEventListener('pointerdown', (e) => {
    if (isEnabled) return;
    const target = e.target;
    if (!(target instanceof Element)) return;
    if (!target.closest('.ytp-mute-button, .ytp-volume-panel, .ytp-volume-slider, .ytp-volume-area')) return;
    lastNativeVolumeIntentAt = Date.now();
  }, true);

  document.addEventListener('keydown', (e) => {
    if (isEnabled) return;
    if (e.key === 'm' || e.key === 'M' || e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      lastNativeVolumeIntentAt = Date.now();
    }
  }, true);

  // Listen for YouTube native video volume changes (capture phase)
  // volumechange doesn't bubble, but capture phase still fires on document
  document.addEventListener('volumechange', (e) => {
    const video = e.target;
    if (video.tagName !== 'VIDEO') return;

    // Avoid feedback loop when already synced.
    if (audioElement) {
      const targetVolume = video.muted ? 0 : video.volume;
      if (video.muted === audioElement.muted && Math.abs(targetVolume - audioElement.volume) < 0.01) return;
    }

    syncVolumeFromNativeVideo(true);
  }, true); // capture phase

  // ── Native UI Injection: YouTube Action Bar ────────────

  function isVideoPage() {
    return window.location.pathname === '/watch' ||
      window.location.pathname.startsWith('/shorts/') ||
      window.location.pathname.startsWith('/embed/');
  }

  function syncNativeButtonState() {
    if (nativeButtonsInjected && !document.querySelector('.ytap-native-wrapper')) {
      nativeButtonsInjected = false;
    }
  }

  let pendingButtonRetry = null;
  let buttonInjectionRequestId = 0;

  function clearPendingButtonRetry() {
    if (pendingButtonRetry) {
      clearTimeout(pendingButtonRetry);
      pendingButtonRetry = null;
    }
  }

  function getNativeButtonWrapper() {
    return document.querySelector('.ytap-native-wrapper');
  }

  function findNativeButtonTarget() {
    const targetSelectors = [
      'ytd-watch-metadata #title',
      '#title.ytd-watch-metadata',
      'ytd-video-primary-info-renderer #title',
      '#title.ytd-video-primary-info-renderer',
      'h1.ytd-video-primary-info-renderer',
      '#video-title',
      '#title h1',
      'ytd-watch-metadata #title-skeleton'
    ];

    for (const selector of targetSelectors) {
      const elements = document.querySelectorAll(selector);
      for (const el of elements) {
        const rect = el?.getBoundingClientRect?.();
        const isVisible = !!rect && rect.width > 0 && rect.height > 0;
        if (el && isVisible) {
          return { target: el, selector };
        }
      }
    }

    return { target: null, selector: null };
  }

  function findStableNativeButtonContainer() {
    const stableSelectors = [
      '#below #above-the-fold',
      'ytd-watch-flexy #below #above-the-fold',
      '#primary-inner #below #above-the-fold',
      '#below',
      '#primary-inner #below'
    ];

    for (const selector of stableSelectors) {
      const container = document.querySelector(selector);
      const rect = container?.getBoundingClientRect?.();
      const isVisible = !!rect && rect.width > 0 && rect.height > 0;
      if (container && isVisible) {
        return { container, selector };
      }
    }

    return { container: null, selector: null };
  }

  function ensureStableNativeButtonHost(container) {
    if (!container) return null;

    let host = container.querySelector(':scope > .ytap-native-host');
    if (host) return host;

    host = document.createElement('div');
    host.className = 'ytap-native-host';
    host.style.cssText = `
      display: flex !important;
      align-items: center !important;
      justify-content: flex-start !important;
      gap: 8px !important;
      width: 100% !important;
      position: relative !important;
      z-index: 9999 !important;
      pointer-events: auto !important;
      margin: 0 0 12px 0 !important;
    `;
    container.insertBefore(host, container.firstChild);
    return host;
  }

  let nativeButtonsStyleInjected = false;
  function ensureNativeButtonsStyles() {
    if (nativeButtonsStyleInjected) return;
    nativeButtonsStyleInjected = true;

    if (document.getElementById('ytap-native-buttons-style')) return;

    const style = document.createElement('style');
    style.id = 'ytap-native-buttons-style';
    style.textContent = `
      .ytap-native-wrapper {
        display: inline-flex !important;
        align-items: center !important;
        gap: 6px !important;
        padding: 4px 6px !important;
        margin: 0 !important;
        border-radius: 12px !important;
        pointer-events: auto !important;
        position: relative !important;
        z-index: 9999 !important;
        visibility: visible !important;
        opacity: 1 !important;

        /* Subtle "pill" treatment for discoverability. */
        background: rgba(0, 0, 0, 0.35) !important;
        border: 1px solid rgba(255, 255, 255, 0.14) !important;
        box-shadow: 0 1px 0 rgba(255, 255, 255, 0.06) inset, 0 10px 24px rgba(0, 0, 0, 0.20) !important;
        backdrop-filter: blur(10px) !important;
        -webkit-backdrop-filter: blur(10px) !important;
      }

      html:not([dark]) .ytap-native-wrapper {
        background: rgba(255, 255, 255, 0.72) !important;
        border: 1px solid rgba(0, 0, 0, 0.10) !important;
        box-shadow: 0 1px 0 rgba(255, 255, 255, 0.85) inset, 0 10px 24px rgba(0, 0, 0, 0.08) !important;
      }

      .ytap-native-wrapper .ytap-native-toggle-btn,
      .ytap-native-wrapper .ytap-native-download-btn {
        width: 36px !important;
        height: 36px !important;
        border-radius: 10px !important;
        display: grid !important;
        place-items: center !important;
        background: transparent !important;
        border: 1px solid transparent !important;
        cursor: pointer !important;
        visibility: visible !important;
        opacity: 1 !important;
        color: var(--yt-spec-text-primary, #fff) !important;
        transition: transform 0.12s ease, background 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease !important;
      }

      .ytap-native-wrapper .ytap-native-toggle-btn:hover,
      .ytap-native-wrapper .ytap-native-download-btn:hover {
        background: rgba(255, 255, 255, 0.10) !important;
        border-color: rgba(255, 255, 255, 0.10) !important;
      }

      html:not([dark]) .ytap-native-wrapper .ytap-native-toggle-btn:hover,
      html:not([dark]) .ytap-native-wrapper .ytap-native-download-btn:hover {
        background: rgba(0, 0, 0, 0.06) !important;
        border-color: rgba(0, 0, 0, 0.08) !important;
      }

      .ytap-native-wrapper .ytap-native-toggle-btn:active,
      .ytap-native-wrapper .ytap-native-download-btn:active {
        transform: translateY(1px) scale(0.98) !important;
      }

      .ytap-native-wrapper .ytap-native-toggle-btn:focus-visible,
      .ytap-native-wrapper .ytap-native-download-btn:focus-visible {
        outline: 2px solid rgba(0, 145, 255, 0.75) !important;
        outline-offset: 2px !important;
      }

      /* Slight "on" affordance without turning it into a badge. */
      .ytap-native-wrapper .ytap-native-toggle-btn[data-enabled="true"] {
        background: rgba(24, 184, 113, 0.14) !important;
        border-color: rgba(24, 184, 113, 0.28) !important;
        box-shadow: 0 0 0 1px rgba(24, 184, 113, 0.08) inset !important;
      }

      html:not([dark]) .ytap-native-wrapper .ytap-native-toggle-btn[data-enabled="true"] {
        background: rgba(24, 184, 113, 0.10) !important;
      }

      /* Speed group: only while audio mode is on. */
      .ytap-native-wrapper .ytap-native-speed {
        display: none !important;
        align-items: center !important;
        gap: 2px !important;
      }

      .ytap-native-wrapper[data-speed="on"] .ytap-native-speed {
        display: inline-flex !important;
      }

      .ytap-native-wrapper .ytap-native-speed-btn {
        min-width: 28px !important;
        height: 28px !important;
        padding: 0 4px !important;
        border-radius: 8px !important;
        background: transparent !important;
        border: 1px solid transparent !important;
        color: var(--yt-spec-text-primary, #fff) !important;
        font: 600 11px/1 system-ui, sans-serif !important;
        cursor: pointer !important;
      }

      .ytap-native-wrapper .ytap-native-speed-btn:hover {
        background: rgba(255, 255, 255, 0.10) !important;
        border-color: rgba(255, 255, 255, 0.10) !important;
      }

      html:not([dark]) .ytap-native-wrapper .ytap-native-speed-btn:hover {
        background: rgba(0, 0, 0, 0.06) !important;
        border-color: rgba(0, 0, 0, 0.08) !important;
      }

      .ytap-native-wrapper .ytap-native-speed #yt-speed-reset {
        min-width: 34px !important;
        font-variant-numeric: tabular-nums !important;
      }

      .ytap-spin {
        animation: ytap-spin 0.9s linear infinite;
        transform-origin: center;
      }

      @keyframes ytap-spin {
        to { transform: rotate(360deg); }
      }
    `;

    (document.head || document.documentElement).appendChild(style);
  }

  function findNativeButtonMount() {
    if (window.location.pathname === '/watch') {
      const { container, selector } = findStableNativeButtonContainer();
      if (container) {
        const host = ensureStableNativeButtonHost(container);
        if (!host) {
          return {
            mode: null,
            container: null,
            target: null,
            selector: null
          };
        }
        return {
          mode: 'stable-container',
          container: host,
          target: null,
          selector
        };
      }
    }

    const { target, selector } = findNativeButtonTarget();
    if (!target) {
      return {
        mode: null,
        container: null,
        target: null,
        selector: null
      };
    }

    return {
      mode: target.parentNode ? 'before-target' : 'append-target',
      container: target.parentNode || target,
      target,
      selector
    };
  }

  function isWrapperPositionedForMount(wrapper, mount) {
    if (!wrapper || !mount?.mode) return false;
    if (mount.mode === 'stable-container') {
      return wrapper.parentNode === mount.container;
    }
    if (mount.mode === 'before-target') {
      return !!mount.target && wrapper.parentNode === mount.target.parentNode && wrapper.nextSibling === mount.target;
    }
    if (mount.mode === 'append-target') {
      return wrapper.parentNode === mount.target;
    }
    return false;
  }

  function mountNativeButtons(wrapper, mount) {
    if (!wrapper || !mount?.mode) return false;

    if (mount.mode === 'stable-container') {
      if (wrapper.parentNode !== mount.container) {
        mount.container.appendChild(wrapper);
      }
      return true;
    }

    if (mount.mode === 'before-target' && mount.target?.parentNode) {
      mount.target.parentNode.insertBefore(wrapper, mount.target);
      return true;
    }

    if (mount.mode === 'append-target' && mount.target) {
      mount.target.appendChild(wrapper);
      return true;
    }

    return false;
  }

  function syncExistingNativeButtons(requestId = buttonInjectionRequestId) {
    if (requestId !== buttonInjectionRequestId) return false;
    if (!isVideoPage()) return false;

    syncNativeButtonState();
    const existingWrapper = getNativeButtonWrapper();
    if (!existingWrapper) return false;

    const mount = findNativeButtonMount();
    if (!mount.mode) return false;

    if (!isWrapperPositionedForMount(existingWrapper, mount)) {
      mountNativeButtons(existingWrapper, mount);
    }

    nativeButtonsInjected = true;
    clearPendingButtonRetry();
    if (typeof window._updateNativeToggle === 'function') {
      window._updateNativeToggle(isEnabled);
    }
    return true;
  }

  function ensureNativeButtons(requestId = buttonInjectionRequestId) {
    if (syncExistingNativeButtons(requestId)) {
      return;
    }
    injectNativeButtons(0, requestId);
  }

  function injectNativeButtons(retryCount = 0, requestId = buttonInjectionRequestId) {
    if (!chrome.runtime?.id) return;
    if (requestId !== buttonInjectionRequestId) return;

    // Only inject buttons on video pages
    if (!isVideoPage()) return;
    ensureNativeButtonsStyles();
    syncNativeButtonState();

    const existingWrappers = Array.from(document.querySelectorAll('.ytap-native-wrapper'));
    const existingWrapper = existingWrappers[0] || null;
    if (existingWrappers.length > 1) {
      // If YouTube swapped DOM and we reinjected, keep one and clean up duplicates.
      for (const extra of existingWrappers.slice(1)) extra.remove();
    }

    // On first load, wait for document to be ready. 
    // On SPA navigation, it will already be 'complete'.
    if (document.readyState !== 'complete' && retryCount === 0) {
      window.addEventListener('load', () => injectNativeButtons(0, requestId), { once: true });
      return;
    }

    const mount = findNativeButtonMount();
    const foundSelector = mount.selector;

    debugLog('[SaveZone] Target search result:', foundSelector ? `Found: ${foundSelector}` : 'No target found', 'target:', mount.mode ? 'ELEMENT' : 'NULL');

    // If target not found, retry with exponential backoff (max 10 retries over ~46 seconds)
    if (!mount.mode) {
      debugLog('[SaveZone] No target found, scheduling retry', retryCount + 1, 'of 10');
      if (retryCount < 10) {
        // Only retry if still on a video page
        if (!isVideoPage()) {
          debugLog('[SaveZone] No longer on video page, stopping retries');
          return;
        }
        const delay = Math.min(1200 * Math.pow(1.3, retryCount), 8000);
        clearPendingButtonRetry();
        pendingButtonRetry = setTimeout(() => {
          pendingButtonRetry = null;
          injectNativeButtons(retryCount + 1, requestId);
        }, delay);
      } else {
        debugLog('[SaveZone] MAX RETRIES EXHAUSTED - giving up');
      }
      return;
    }

    debugLog('[SaveZone] About to inject buttons into:', foundSelector);

    // If wrapper already exists, move it to the new title container instead of re-creating.
    if (existingWrapper) {
      const alreadyPositioned = isWrapperPositionedForMount(existingWrapper, mount);
      if (alreadyPositioned) {
        nativeButtonsInjected = true;
        clearPendingButtonRetry();
        if (typeof window._updateNativeToggle === 'function') {
          window._updateNativeToggle(isEnabled);
        }
        return;
      }
      mountNativeButtons(existingWrapper, mount);
      nativeButtonsInjected = true;
      clearPendingButtonRetry();
      if (typeof window._updateNativeToggle === 'function') {
        window._updateNativeToggle(isEnabled);
      }
      return;
    }

    // Create wrapper (CSS handles visuals; JS only ensures we mount correctly)
    const wrapper = document.createElement('div');
    wrapper.className = 'ytap-native-wrapper';

    // 1. Toggle Button - minimal icon
    const toggleBtn = document.createElement('button');
    toggleBtn.className = 'ytap-native-toggle-btn';
    toggleBtn.id = 'ytap-native-toggle';
    toggleBtn.type = 'button';
    toggleBtn.setAttribute('aria-label', 'Toggle SaveZone Audio Mode');
    toggleBtn.title = 'Toggle SaveZone Audio Mode';

    const updateToggleIcon = (enabled) => {
      wrapper.dataset.speed = enabled ? 'on' : 'off';
      toggleBtn.dataset.enabled = enabled ? 'true' : 'false';
      toggleBtn.setAttribute('aria-pressed', enabled ? 'true' : 'false');
      setHTML(toggleBtn, isLoading ? `
        <svg class="ytap-spin" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M21 12a9 9 0 1 1-6.219-8.56"/>
        </svg>
      ` : `
	        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
	          ${enabled ?
        '<path d="M11 5L6 9H2v6h4l5 4V5z"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>' :
        '<polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/>'
      }
	        </svg>
	      `);
    };

    toggleBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const newState = applyAudioModeState(!isEnabled, 'native-toggle');
      updateToggleIcon(newState);
    });

    // 2. Download Button - minimal icon
    const downloadBtn = document.createElement('button');
    downloadBtn.className = 'ytap-native-download-btn';
    downloadBtn.id = 'ytap-native-download';
    downloadBtn.type = 'button';
    downloadBtn.setAttribute('aria-label', 'Download via SaveZone');
    downloadBtn.title = 'Download via SaveZone';
    setHTML(downloadBtn, `
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
        <polyline points="7 10 12 15 17 10"/>
        <line x1="12" y1="15" x2="12" y2="3"/>
      </svg>
    `);

    downloadBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (chrome.runtime?.id) {
        persistSetting({ openDownloadPanel: true });
        safeSend({ type: 'OPEN_POPUP' });
      }
    });

    // 3. Speed group: − / current / + in the same row, between video and title.
    const speedGroup = document.createElement('span');
    speedGroup.className = 'ytap-native-speed';
    speedGroup.setAttribute('role', 'group');
    speedGroup.setAttribute('aria-label', 'Playback speed');

    const speedDown = document.createElement('button');
    speedDown.className = 'ytap-native-speed-btn';
    speedDown.id = 'yt-speed-down';
    speedDown.type = 'button';
    speedDown.setAttribute('aria-label', 'Slower');
    speedDown.title = 'Slower';
    speedDown.textContent = '−';

    const speedReset = document.createElement('button');
    speedReset.className = 'ytap-native-speed-btn';
    speedReset.id = 'yt-speed-reset';
    speedReset.type = 'button';
    speedReset.setAttribute('aria-label', 'Reset playback speed');
    speedReset.title = 'Reset to 1x';
    speedReset.textContent = '1x';

    const speedUp = document.createElement('button');
    speedUp.className = 'ytap-native-speed-btn';
    speedUp.id = 'yt-speed-up';
    speedUp.type = 'button';
    speedUp.setAttribute('aria-label', 'Faster');
    speedUp.title = 'Faster';
    speedUp.textContent = '+';

    speedDown.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      applyPlaybackSpeed(SaveZoneSpeed.next(playbackSpeed, -1));
    });
    speedUp.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      applyPlaybackSpeed(SaveZoneSpeed.next(playbackSpeed, 1));
    });
    speedReset.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      applyPlaybackSpeed(SaveZoneSpeed.reset());
    });

    speedGroup.appendChild(speedDown);
    speedGroup.appendChild(speedReset);
    speedGroup.appendChild(speedUp);

    wrapper.appendChild(toggleBtn);
    wrapper.appendChild(downloadBtn);
    wrapper.appendChild(speedGroup);
    updateToggleIcon(isEnabled);
    syncPlaybackSpeedControls();

    mountNativeButtons(wrapper, mount);

    debugLog('[SaveZone] Buttons injected between video and title');

    // Mark as injected to prevent re-injection
    nativeButtonsInjected = true;
    clearPendingButtonRetry();

    // Keep active icon in sync
    window._updateNativeToggle = updateToggleIcon;
  }

  // Track if buttons are already injected to prevent infinite re-injection
  let nativeButtonsInjected = false;

  // Observer to handle YouTube's dynamic page updates (SPA navigation) with debounce
  let injectionTimeout = null;
  const nativeObserver = new MutationObserver((mutations) => {
    // Only trigger if we see additions to the DOM
    let shouldTry = false;
    for (const m of mutations) {
      if (m.addedNodes.length > 0) {
        shouldTry = true;
        break;
      }
    }
    if (!shouldTry) return;

    syncNativeButtonState();

    // Skip if already injected and still present
    if (nativeButtonsInjected) return;

    if (injectionTimeout) clearTimeout(injectionTimeout);
    injectionTimeout = setTimeout(() => {
      // Still check runtime ID, but DON'T check isEnabled here. 
      // We need the toggle button even if currently disabled.
      if (!chrome.runtime?.id) return;
      injectNativeButtons(0, buttonInjectionRequestId);
    }, 500);
  });

  nativeObserver.observe(document.body, { childList: true, subtree: true });

  // Debounce timer for navigation events
  let navDebounceTimer = null;
  let lastNavUrl = window.location.href;

  // Unified handler for new video detection
  function handleNewVideo() {
    // Debounce rapid successive calls
    if (navDebounceTimer) clearTimeout(navDebounceTimer);
    navDebounceTimer = setTimeout(() => {
      doHandleNewVideo();
    }, 300);
  }

  function doHandleNewVideo() {    if (!isVideoPage()) return;
    syncNativeButtonState();

    const newVideoId = getVideoId();
    if (!newVideoId) return;
    if (newVideoId === loadingVideoId) {
      const inFlight = activeSession?.streamRequestState === SESSION_STREAM_STATE.IN_FLIGHT;
      if (inFlight) {
        ensureNativeButtons(buttonInjectionRequestId);
        return;
      }
      // The earlier attempt for this video ended (failed, aborted or was
      // replaced) but left loadingVideoId set. Refusing here is what made a
      // video that failed once impossible to open again; clear it and retry.
      debugLog(`[SaveZone] retrying ${newVideoId}: loadingVideoId was stale`);
      loadingVideoId = null;
    }
    // If we're already loading/loaded this video (currentVideoId set, loadingVideoId cleared),
    // just ensure buttons and return. Don't invalidate the session.
    if (newVideoId === currentVideoId) {
      ensureNativeButtons(buttonInjectionRequestId);
      return;
    }
    if (newVideoId === currentVideoId && document.querySelector('.ytp-native-wrapper')) return;

    // Set loadingVideoId EARLY to prevent race condition with yt-navigate-finish events
    // that fire multiple times during SPA navigation. This must happen before
    // invalidateNavigationRequest() so subsequent events will hit the early return above.
    loadingVideoId = newVideoId;

    invalidateNavigationRequest();
    streamRetryCount = 0;
    reconnectAttempts = 0;
    currentVideoId = null;
    currentAudioInfo = null;
    clearPendingButtonRetry();
    buttonInjectionRequestId += 1;

    if (audioElement) {
      pauseMedia(audioElement, 'navigation');
    }
    cleanupNavigationArtifacts();

    const session = createSession(newVideoId, SESSION_TRIGGER.SIDEBAR);
    debugLog(`[SaveZone:DEBUG] doHandleNewVideo created session=${session.sessionId}, calling processCurrentVideo`);
    updateSessionStatus(SESSION_STATUS.LOADING_STREAM);

    ensureNativeButtons(buttonInjectionRequestId);
    const result = processCurrentVideo(true, newVideoId);
    debugLog(`[SaveZone:DEBUG] processCurrentVideo returned: ${result}`);
  }

  // The refresh button, for real: re-read the video in front of him and
  // resolve it again from scratch. A redraw is not enough, because a failed
  // load can leave this page holding a dead id, a dead session and a dead
  // stream URL, and the engine may still have the old resolve cached.
  async function refreshCurrentVideo(reason = 'manual') {
    const videoId = getVideoId();
    if (!videoId) return false;
    debugLog(`[SaveZone] refresh(${reason}) for ${videoId}`);
    // An explicit refresh means "do it now". Re-read the switch instead of
    // trusting the flag in memory: a stray broadcast or a per-tab override can
    // leave it false, and then every resolve returns before it asks the
    // engine, which is exactly how a refresh used to do nothing.
    // A refresh is the user asking for audio on this tab, whatever the global
    // switch says and whatever a previous navigation left behind. The toggle
    // sets a per-tab override; a navigation can drop it, and then the refresh
    // used to return before it asked the engine for anything.
    isEnabled = true;
    isEnabledResolved = true;
    try { sessionStorage.setItem('ytap_enabled', 'true'); } catch (e) { /* storage may be blocked */ }
    if (navDebounceTimer) { clearTimeout(navDebounceTimer); navDebounceTimer = null; }
    invalidateNavigationRequest();
    streamRetryCount = 0;
    reconnectAttempts = 0;
    currentVideoId = null;
    currentAudioInfo = null;
    loadingVideoId = null;
    clearPendingButtonRetry();
    if (audioElement) {
      pauseMedia(audioElement, 'refresh');
    }
    cleanupNavigationArtifacts();
    // Ask the engine for a fresh resolve, not the URL it cached earlier.
    freshResolveRequested = true;
    createSession(videoId, SESSION_TRIGGER.MANUAL_RETRY);
    updateSessionStatus(SESSION_STATUS.LOADING_STREAM);
    ensureNativeButtons(buttonInjectionRequestId);
    return processCurrentVideo(true, videoId);
  }

  // Listen for YouTube's navigation completion events
  ['yt-navigate-finish', 'yt-page-data-updated'].forEach(event => {
    window.addEventListener(event, handleNewVideo);
  });

  // Fallback: poll for URL changes (handles external links, sidebar clicks, etc.)
  setInterval(() => {
    if (window.location.href !== lastNavUrl) {
      lastNavUrl = window.location.href;
      doHandleNewVideo();
    }
  }, 1000);

  // Handle back/forward navigation
  window.addEventListener('popstate', () => {
    lastNavUrl = window.location.href;
    handleNewVideo();
  });

  function setIsLoading(state) {
    if (isLoading === state) return;
    isLoading = state;

    // Update miniplayer
    const player = document.querySelector('.yt-audio-player');
    if (player) {
      if (isLoading) player.classList.add('is-loading');
      else player.classList.remove('is-loading');
    }

    // Update native bar button
    if (typeof window._updateNativeToggle === 'function') {
      window._updateNativeToggle(isEnabled);
    }

    // Broadcast immediately to popup with normalized progress values.
    broadcastProgressUpdate();
  }

  function getProgressSnapshot() {
    const fallbackDuration = Number(currentAudioInfo?.duration);
    const rawDuration = audioElement && Number.isFinite(audioElement.duration)
      ? Number(audioElement.duration)
      : (Number.isFinite(fallbackDuration) ? fallbackDuration : 0);
    const duration = rawDuration > 0 ? rawDuration : 0;

    const rawCurrentTime = audioElement && Number.isFinite(audioElement.currentTime)
      ? Number(audioElement.currentTime)
      : 0;
    const currentTime = duration > 0
      ? Math.max(0, Math.min(rawCurrentTime, duration))
      : Math.max(0, rawCurrentTime);
    const position = duration > 0 ? (currentTime / duration) : 0;

    return { currentTime, duration, position };
  }

  function renderMiniplayerProgress(progress) {
    const fill = document.querySelector('.ytap-progress-fill');
    const compactProgress = document.querySelector('.ytap-compact-progress');
    const timeCurrent = document.querySelector('.ytap-time-current');
    const timeTotal = document.querySelector('.ytap-time-total');
    const pct = Math.max(0, Math.min(100, progress.position * 100));

    if (fill) fill.style.width = pct + '%';
    if (compactProgress) compactProgress.style.width = pct + '%';
    if (timeCurrent) timeCurrent.textContent = formatTimeShort(progress.currentTime);
    if (timeTotal && progress.duration > 0) {
      timeTotal.textContent = formatTimeShort(progress.duration);
    }
  }

  function broadcastProgressUpdate(progress = null) {
    const snapshot = progress || getProgressSnapshot();
    safeSend({
      type: 'PROGRESS_UPDATED',
      videoId: currentVideoId || getVideoId(),
      currentTime: snapshot.currentTime,
      duration: snapshot.duration,
      position: snapshot.position,
      isLoading: isLoading
    });
    return snapshot;
  }

  // ── Audio Mode Overlay ────────────────────────────────────────────────────
  // Shows a beautiful "audio only" screen over the hidden video player
  // Supports 5 overlay styles: thumbnail, minimal, waveform, gradient, lyrics

  let currentOverlayStyle = 'thumbnail';

  const overlayStyles = {
    thumbnail: (videoId) => {
      const thumbUrl = `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg`;
      return `
        <style>
          #yt-audio-overlay {
            position: absolute;
            inset: 0;
            z-index: 50;
            overflow: hidden;
            border-radius: inherit;
            display: flex;
            align-items: center;
            justify-content: center;
            cursor: default;
            pointer-events: none;
          }
          #yt-audio-overlay .ytao-bg {
            position: absolute;
            inset: -20px;
            background-image: url('${thumbUrl}');
            background-size: cover;
            background-position: center;
            filter: blur(18px) brightness(0.35) saturate(1.4);
            transform: scale(1.08);
          }
          #yt-audio-overlay .ytao-card {
            position: relative;
            display: flex;
            flex-direction: column;
            align-items: center;
            gap: 14px;
          }
          #yt-audio-overlay .ytao-thumb {
            width: 120px;
            height: 120px;
            border-radius: 12px;
            background-image: url('${thumbUrl}');
            background-size: cover;
            background-position: center;
            box-shadow: 0 8px 40px rgba(0,0,0,0.7);
          }
          #yt-audio-overlay .ytao-badge {
            display: flex;
            align-items: center;
            gap: 6px;
            background: rgba(255,255,255,0.08);
            backdrop-filter: blur(8px);
            border: 1px solid rgba(255,255,255,0.14);
            border-radius: 999px;
            padding: 6px 14px;
            color: rgba(255,255,255,0.85);
            font-family: 'Inter', -apple-system, sans-serif;
            font-size: 12px;
            font-weight: 500;
            letter-spacing: 0.02em;
          }
          @keyframes ytao-pulse {
            0%, 100% { opacity: 0.6; transform: scale(1); }
            50% { opacity: 1; transform: scale(1.12); }
          }
          #yt-audio-overlay .ytao-icon {
            animation: ytao-pulse 2s ease-in-out infinite;
          }
        </style>
        <div class="ytao-bg"></div>
        <div class="ytao-card">
          <div class="ytao-thumb"></div>
          <div class="ytao-badge">
            <svg class="ytao-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>
            </svg>
            Audio Only Mode
          </div>
        </div>
      `;
    },
    minimal: () => {
      return `
        <style>
          #yt-audio-overlay {
            position: absolute;
            inset: 0;
            z-index: 50;
            overflow: hidden;
            border-radius: inherit;
            display: flex;
            align-items: center;
            justify-content: center;
            cursor: default;
            pointer-events: none;
          }
          #yt-audio-overlay .ytao-minimal-icon {
            width: 48px;
            height: 48px;
            display: flex;
            align-items: center;
            justify-content: center;
            background: rgba(255,255,255,0.1);
            border-radius: 50%;
            box-shadow: 0 0 30px rgba(255,255,255,0.2);
          }
          #yt-audio-overlay .ytao-minimal-icon svg {
            color: rgba(255,255,255,0.9);
          }
          @keyframes ytao-minimal-pulse {
            0%, 100% { opacity: 0.7; transform: scale(1); }
            50% { opacity: 1; transform: scale(1.05); }
          }
          #yt-audio-overlay .ytao-minimal-icon {
            animation: ytao-minimal-pulse 2s ease-in-out infinite;
          }
        </style>
        <div class="ytao-minimal-icon">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>
          </svg>
        </div>
      `;
    },
    waveform: () => {
      const bars = Array(8).fill(0).map((_, i) => {
        const height = 20 + Math.floor(Math.random() * 60);
        return `<div class="ytao-bar" style="height: ${height}px; animation-delay: ${i * 0.1}s;"></div>`;
      }).join('');
      return `
        <style>
          #yt-audio-overlay {
            position: absolute;
            inset: 0;
            z-index: 50;
            overflow: hidden;
            border-radius: inherit;
            display: flex;
            align-items: center;
            justify-content: center;
            cursor: default;
            pointer-events: none;
            background: linear-gradient(135deg, #0f0f0f 0%, #1a1a2e 50%, #16213e 100%);
          }
          #yt-audio-overlay .ytao-waveform {
            display: flex;
            align-items: center;
            gap: 6px;
            padding: 20px 30px;
            background: rgba(255,255,255,0.05);
            border-radius: 16px;
            backdrop-filter: blur(10px);
            border: 1px solid rgba(255,255,255,0.1);
          }
          #yt-audio-overlay .ytao-bar {
            width: 6px;
            background: linear-gradient(to top, #00d4ff, #7c3aed);
            border-radius: 3px;
            animation: ytao-wave 1.2s ease-in-out infinite;
          }
          @keyframes ytao-wave {
            0%, 100% { transform: scaleY(0.4); opacity: 0.6; }
            50% { transform: scaleY(1); opacity: 1; }
          }
        </style>
        <div class="ytao-waveform">
          ${bars}
        </div>
      `;
    },
    gradient: () => {
      return `
        <style>
          #yt-audio-overlay {
            position: absolute;
            inset: 0;
            z-index: 50;
            overflow: hidden;
            border-radius: inherit;
            display: flex;
            align-items: center;
            justify-content: center;
            cursor: default;
            pointer-events: none;
            background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
          }
          #yt-audio-overlay .ytao-gradient-icon {
            width: 80px;
            height: 80px;
            display: flex;
            align-items: center;
            justify-content: center;
            background: rgba(255,255,255,0.08);
            border-radius: 50%;
            box-shadow: 0 0 60px rgba(124, 58, 237, 0.3), 0 0 120px rgba(0, 212, 255, 0.2);
            border: 1px solid rgba(255,255,255,0.1);
          }
          #yt-audio-overlay .ytao-gradient-icon svg {
            color: rgba(255,255,255,0.9);
          }
          @keyframes ytao-gradient-pulse {
            0%, 100% { transform: scale(1); opacity: 0.8; }
            50% { transform: scale(1.05); opacity: 1; }
          }
          #yt-audio-overlay .ytao-gradient-icon {
            animation: ytao-gradient-pulse 3s ease-in-out infinite;
          }
        </style>
        <div class="ytao-gradient-icon">
          <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>
          </svg>
        </div>
      `;
    }
  };

  // ── Load Settings ────────────────────────────────────────────────────────
  debugLog('[SaveZone] Script loaded, checking chrome.runtime...');
  if (!chrome.runtime?.id) {
    debugLog('[SaveZone] ERROR: chrome.runtime.id not available - extension may not be enabled');
    return;
  }
  debugLog('[SaveZone] Extension ID:', chrome.runtime.id);
  safeStorageGet(['extensionEnabled', 'preferredSpeed', 'miniplayerOpacity', 'overlayStyle'], (result) => {
    if (!chrome.runtime?.id) return;
    const globalEnabled = result.extensionEnabled === true;
    const tabOverride = sessionStorage.getItem('ytap_enabled');

    if (tabOverride !== null) {
      isEnabled = (tabOverride === 'true');
    } else {
      isEnabled = globalEnabled;
    }

    if (result.preferredSpeed) {
      playbackSpeed = parseFloat(result.preferredSpeed);
      if (audioElement) audioElement.playbackRate = playbackSpeed;
    }
    // Load mini player opacity
    const savedOpacity = result.miniplayerOpacity || 1;
    if (savedOpacity < 1) {
      window._savedOpacity = savedOpacity;
    }
    // Load overlay style
    if (result.overlayStyle && overlayStyles[result.overlayStyle]) {
      currentOverlayStyle = result.overlayStyle;
    }
    isEnabledResolved = true;
    restoreFocusMode();
    restoreAutoplay();
    restoreRTL();

    if (isEnabled) {
      // Apply aggressive block immediately to show overlay on first visit
      const videoId = getVideoId();
      if (videoId) {
        applyAggressiveBlock();
      }
    }
    // Don't call processCurrentVideo() here - the retry mechanism in processCurrentVideo
    // will handle it once isEnabledResolved becomes true. Calling it here without
    // forceReload=true would cause it to return early due to loadingVideoId check.
    injectNativeButtons();
  });

  function showAudioOverlay(videoId) {
    // Guard: don't show if disabled or no video ID
    if (!isEnabled || !videoId) return;

    const isOverlayTargetActive = () => {
      const liveVideoId = getVideoId();
      if (videoId === loadingVideoId || videoId === liveVideoId) {
        return true;
      }
      return loadingVideoId === null && videoId === currentVideoId;
    };

    // Only remove normal overlay, NOT error overlay.
    // Error overlay is cleared only when:
    // 1. User clicks "Try Again" or "Watch Video Instead"
    // 2. Audio successfully starts playing
    const normalOverlay = document.getElementById('yt-audio-overlay');
    if (normalOverlay) normalOverlay.remove();

    const hqdefaultUrl = `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg`;

    // We need to wait for the YouTube player to actually exist before we can attach to it
    const tryShow = (retryCount = 0) => {
      // Stop retrying if state not resolved, disabled, or we navigated to a different video
      if (!isEnabledResolved || !isEnabled || !isOverlayTargetActive()) return;

      const playerEl = document.querySelector('#movie_player, .html5-video-container, ytd-player');
      if (!playerEl) {
        if (retryCount < 30) { // Try for ~15 seconds
          setTimeout(() => tryShow(retryCount + 1), 500);
        }
        return;
      }

      // For thumbnail style, load the image first
      if (currentOverlayStyle === 'thumbnail') {
        const img = new Image();
        let resolved = false;

        const resolve = (url) => {
          if (resolved) return;
          if (!isEnabled || !isOverlayTargetActive()) return;

          resolved = true;
          if (document.getElementById('yt-audio-overlay')) return;
          showOverlayWithStyle(videoId, currentOverlayStyle, url);
        };

        img.onload = () => {
          if (img.naturalWidth >= 600) {
            resolve(`https://i.ytimg.com/vi/${videoId}/maxresdefault.jpg`);
          } else {
            resolve(hqdefaultUrl);
          }
        };
        img.onerror = () => resolve(hqdefaultUrl);
        img.src = `https://i.ytimg.com/vi/${videoId}/maxresdefault.jpg`;

        // Fallback retry
        if (retryCount < 10) {
          setTimeout(() => {
            if (isEnabled && isOverlayTargetActive() && !document.getElementById('yt-audio-overlay')) {
              tryShow(retryCount + 1);
            }
          }, 1000);
        }
      } else {
        // For non-thumbnail styles, show immediately
        showOverlayWithStyle(videoId, currentOverlayStyle);

        // Retry logic for non-thumbnail styles too
        if (retryCount < 10) {
          setTimeout(() => {
            if (isEnabled && isOverlayTargetActive() && !document.getElementById('yt-audio-overlay')) {
              tryShow(retryCount + 1);
            }
          }, 1000);
        }
      }
    };

    tryShow();
  }

  function showOverlayWithStyle(videoId, style, thumbUrl) {
    const overlay = document.createElement('div');
    overlay.id = 'yt-audio-overlay';

    const renderer = overlayStyles[style] || overlayStyles.thumbnail;
    setHTML(overlay, renderer(videoId, thumbUrl));

    // Inject into the YouTube player container (not document.body)
    const playerEl = document.querySelector('#movie_player, .html5-video-container, ytd-player');
    if (playerEl) {
      // Ensure the container is position:relative so our absolute overlay works
      if (getComputedStyle(playerEl).position === 'static') {
        playerEl.style.position = 'relative';
      }
      playerEl.appendChild(overlay);
    }
  }

  function removeAudioOverlay() {
    const overlay = document.getElementById('yt-audio-overlay');
    if (overlay) overlay.remove();
  }

  function showConnectionError(errorState = null) {
    const errorInfo = errorState || lastUserFacingError || {
      title: 'Audio mode could not start',
      message: 'SaveZone could not load the audio stream for this video.',
      hint: 'Try again, or switch back to normal video playback.'
    };

    // Remove any existing error overlay first
    const existingError = document.getElementById('yt-audio-error-overlay');
    if (existingError) existingError.remove();

    // Always apply aggressive block FIRST to ensure video stays hidden
    applyAggressiveBlock();

    const playerEl = document.querySelector('#movie_player, .html5-video-container, ytd-player');
    if (!playerEl) return; // Block applied but no overlay UI yet

    const errorOverlay = document.createElement('div');
    errorOverlay.id = 'yt-audio-error-overlay';
    setHTML(errorOverlay, `
      <style>
        #yt-audio-error-overlay {
          position: absolute;
          inset: 0;
          z-index: 100;
          display: flex;
          align-items: center;
          justify-content: center;
          background:
            radial-gradient(circle at top, rgba(37,99,235,0.12), transparent 45%),
            rgba(6,10,18,0.9);
          border-radius: inherit;
          cursor: default;
          padding: 24px;
          box-sizing: border-box;
          pointer-events: auto;
        }
        #yt-audio-error-overlay .error-card {
          width: min(100%, 420px);
          overflow-wrap: anywhere;
          max-height: 100%;
          overflow-y: auto;
          padding: 24px 22px;
          border-radius: 20px;
          background: rgba(15,23,42,0.92);
          border: 1px solid rgba(255,255,255,0.08);
          box-shadow: 0 16px 48px rgba(0,0,0,0.45);
          text-align: center;
          color: rgba(255,255,255,0.95);
          font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
        }
        #yt-audio-error-overlay .error-icon {
          width: 56px;
          height: 56px;
          display: flex;
          align-items: center;
          justify-content: center;
          margin: 0 auto 14px;
          background: rgba(239,68,68,0.14);
          border: 1px solid rgba(248,113,113,0.22);
          border-radius: 50%;
        }
        #yt-audio-error-overlay .error-icon svg {
          color: #f87171;
        }
        #yt-audio-error-overlay .error-text {
          font-size: 18px;
          font-weight: 700;
          line-height: 1.3;
          margin-bottom: 8px;
        }
        #yt-audio-error-overlay .error-message {
          color: rgba(255,255,255,0.78);
          font-size: 14px;
          line-height: 1.5;
          margin-bottom: 8px;
        }
        #yt-audio-error-overlay .error-hint {
          color: rgba(148,163,184,0.95);
          font-size: 12px;
          line-height: 1.45;
        }
        #yt-audio-error-overlay .error-actions {
          display: flex;
          justify-content: center;
          gap: 10px;
          flex-wrap: wrap;
          margin-top: 18px;
        }
        #yt-audio-error-overlay .action-btn {
          min-width: 134px;
          padding: 10px 16px;
          border-radius: 10px;
          font-size: 13px;
          font-weight: 600;
          cursor: pointer;
          transition: transform 0.15s ease, background 0.2s ease, border-color 0.2s ease;
        }
        #yt-audio-error-overlay .action-btn:hover {
          transform: translateY(-1px);
        }
        #yt-audio-error-overlay .retry-btn {
          background: #2563eb;
          color: white;
          border: none;
        }
        #yt-audio-error-overlay .retry-btn:hover {
          background: #1d4ed8;
        }
        #yt-audio-error-overlay .secondary-btn {
          background: rgba(255,255,255,0.04);
          color: rgba(255,255,255,0.92);
          border: 1px solid rgba(255,255,255,0.12);
        }
        #yt-audio-error-overlay .secondary-btn:hover {
          background: rgba(255,255,255,0.08);
          border-color: rgba(255,255,255,0.2);
        }
      </style>
      <div class="error-card" role="alert" aria-live="assertive">
        <div class="error-icon">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>
            <line x1="12" y1="9" x2="12" y2="13"/>
            <line x1="12" y1="17" x2="12.01" y2="17"/>
          </svg>
        </div>
        <div class="error-text"></div>
        <div class="error-message"></div>
        <div class="error-hint"></div>
        <div class="error-actions">
          <button class="action-btn retry-btn" id="yt-error-retry-btn">Try Again</button>
          <button class="action-btn secondary-btn" id="yt-error-disable-btn">Watch Video Instead</button>
        </div>
      </div>
    `);

    errorOverlay.querySelector('.error-text').textContent = errorInfo.title || 'Audio mode could not start';
    errorOverlay.querySelector('.error-message').textContent = errorInfo.message || 'The audio stream could not be loaded.';
    errorOverlay.querySelector('.error-hint').textContent = errorInfo.hint || 'Run launchers/windows/SAVEZONE_REPORT.cmd if this continues.';
    playerEl.appendChild(errorOverlay);

    const retryBtn = document.getElementById('yt-error-retry-btn');
    if (retryBtn && errorInfo.action === 'reload') {
      // The one case a reload really is the fix: say so on the button, and do it.
      retryBtn.textContent = 'Reload the page';
      retryBtn.addEventListener('click', () => {
        window.location.reload();
      });
    } else if (retryBtn) {
      retryBtn.addEventListener('click', () => {
        const errorOverlay = document.getElementById('yt-audio-error-overlay');
        if (errorOverlay) errorOverlay.remove();
        clearUserFacingErrorState();
        streamRetryCount = 0;
        reconnectAttempts = 0;
        logRecoveryAction('manual-retry');
        processCurrentVideo(true, getVideoId());
      });
    }

    const disableBtn = document.getElementById('yt-error-disable-btn');
    if (disableBtn) {
      disableBtn.addEventListener('click', () => {
        const errorOverlay = document.getElementById('yt-audio-error-overlay');
        if (errorOverlay) errorOverlay.remove();
        clearUserFacingErrorState();
        if (lastTransitionResumeTime > 0) {
          lastKnownAudioTime = lastTransitionResumeTime;
        }
        logRecoveryAction('watch-native-video');
        turnOffAudioModeFromError();
      });
    }
  }

  function updateOverlayStyle(newStyle) {
    if (overlayStyles[newStyle]) {
      currentOverlayStyle = newStyle;
      const vid = getVideoId();
      if (vid && isEnabled) {
        showAudioOverlay(vid);
      }
    }
  }
  // ─────────────────────────────────────────────────────────────────────────

  function applyAggressiveBlock() {
    if (!document.getElementById('yt-audio-block-style')) {
      const style = document.createElement('style');
      style.id = 'yt-audio-block-style';
      style.textContent = `
        video.html5-main-video { opacity: 0 !important; pointer-events: none !important; }
        .ytp-cued-thumbnail-overlay { display: none !important; }
      `;
      document.head.appendChild(style);
    }

    // Show audio overlay on the player
    const vid = getVideoId();
    if (vid) showAudioOverlay(vid);

    // Immediate pause of any existing video
    const nativePlayer = document.querySelector('video');
    if (nativePlayer) pauseMedia(nativePlayer, 'block-native-video');

    // Apply RTL fix if enabled (handled by restoreRTL now, but keep for state sync)
    restoreRTL();
  }

  function removeAggressiveBlock(resumeTime = null) {
    removeAudioOverlay();
    if (resumeTime !== null && resumeTime > 0) {
      // Post-aggressive-block cleanup: this path is primarily for re-syncing
      // after a manual unblock or navigation.
      const p = safeSend({
        type: 'SEEK_NATIVE_PLAYER',
        time: resumeTime
      });

      const fallback = () => {
        // Fallback: direct DOM manipulation
        const style = document.getElementById('yt-audio-block-style');
        if (style) style.remove();
        const nativePlayer = document.querySelector('video');
        if (nativePlayer) {
          nativePlayer.currentTime = resumeTime;
          playMedia(nativePlayer, 'native-fallback').catch(e => debugLog('Native play failed:', e && e.name));
        }
      };

      if (p && typeof p.catch === 'function') {
        p.catch(fallback);
      } else {
        // Safe fallback not supported or not needed
      }
    } else {
      // No seek needed — just unblock and play
      const style = document.getElementById('yt-audio-block-style');
      if (style) style.remove();
      const nativePlayer = document.querySelector('video');
      if (nativePlayer) playMedia(nativePlayer, 'native-unblock').catch(e => debugLog('Native play failed:', e && e.name));

    }
  }



  // Prevent video from playing even for a second (Capture phase)
  document.addEventListener('play', (e) => {
    if (e.target.tagName !== 'VIDEO') return;
    if (e.target.closest('#yt-audio-player-container')) return; // Don't block our mini player

    // Block ALL video play until extension state is resolved
    if (!isEnabledResolved) {
      e.preventDefault();
      pauseMedia(e.target, 'block-video-until-resolved');
      return;
    }

    // Once resolved, block if extension is enabled
    if (isEnabled) {
      e.preventDefault();
      pauseMedia(e.target, 'block-video-enabled');
    }
  }, true);

  function getVideoId() {
    const url = new URL(window.location.href);
    if (url.pathname === '/watch') {
      return url.searchParams.get('v');
    }
    if (url.pathname.startsWith('/shorts/')) {
      const match = url.pathname.match(/\/shorts\/([a-zA-Z0-9_-]{11})/);
      if (match) return match[1];
    }
    if (url.pathname.startsWith('/embed/')) {
      const match = url.pathname.match(/\/embed\/([a-zA-Z0-9_-]{11})/);
      if (match) return match[1];
    }
    return null;
  }

  async function fetchStreamUrl(videoId, formatId = null, controller = null, audioLang = null) {
    const activeController = controller || new AbortController();
    let didTimeout = false;
    let timeout = null;
    let staleRetryUsed = false;
    clearUserFacingErrorState();

    try {
      timeout = setTimeout(() => {
        didTimeout = true;
        activeController.abort();
      }, 60000);

      let fetchUrl = `/stream/${videoId}`;
      const params = [];
      if (formatId) params.push(`format_id=${encodeURIComponent(formatId)}`);
      if (audioLang) params.push(`audio_lang=${encodeURIComponent(audioLang)}`);
      if (freshResolveRequested) {
        // The refresh button: do not let a URL the engine resolved before the
        // failure answer for the video in front of him now.
        freshResolveRequested = false;
        params.push('refresh=1');
      }
      if (params.length) fetchUrl += `?${params.join('&')}`;

      debugLog('[SaveZone] Fetching stream URL for:', videoId);
      let response = await engineFetchViaBackground(fetchUrl);
      clearTimeout(timeout);

      if (!response.ok) {
        const text = await response.text().catch(() => '');
        let failureStatus = response.status;
        let failureText = text;

        // YouTube answers with a player response built from a stale page when
        // the request looks old ("The page needs to be reloaded"). The engine
        // already walks its other clients; if it still says so, ask once more
        // after a short pause instead of telling him to reload a page that
        // SaveZone can refresh itself.
        if (!staleRetryUsed && engineFailureCode(failureText) === 'PAGE_STALE') {
          staleRetryUsed = true;
          debugLog('[SaveZone] Stale player response; asking the engine once more');
          await new Promise((resolve) => setTimeout(resolve, 1200));
          const staleQuery = (fetchUrl.indexOf('?') === -1 ? '?' : '&') + 'fresh=1';
          const retry = await engineFetchViaBackground(fetchUrl + staleQuery);
          if (retry.ok) {
            response = retry;
            debugLog('[SaveZone] The second request resolved the stream');
          } else {
            failureStatus = retry.status;
            failureText = await retry.text().catch(() => '');
          }
        }
        // A format id saved on another video may not exist on this one; the
        // engine then answers 400 with yt-dlp's "Requested format is not
        // available". Ask once more with the engine's own format choice before
        // giving up on the video.
        const retryableFormat = PS && (typeof PS.isRetryableFormatDetail === 'function'
          ? PS.isRetryableFormatDetail(text)
          : PS.isFormatErrorDetail(text));
        if (formatId && retryableFormat) {
          debugLog('[SaveZone] Requested format is not available; retrying with the engine default');
          const retryQuery = audioLang ? `?audio_lang=${encodeURIComponent(audioLang)}` : '';
          const retry = await engineFetchViaBackground(`/stream/${videoId}${retryQuery}`);
          if (retry.ok) {
            response = retry;
            debugLog('[SaveZone] Stream resolved with the engine default format');
          } else {
            failureStatus = retry.status;
            failureText = await retry.text().catch(() => '');
          }
        }
        if (!response.ok) {
          const failureCode = engineFailureCode(failureText);
          // The console and the popup's Errors page read this line, so it ends
          // in the same words the card uses: a bare code there is the same
          // defect as a bare "rolled_back" in Diagnostics.
          const failureWords = failureCode && ENGINE_FAILURE_TEXT[failureCode]
            ? `: ${ENGINE_FAILURE_TEXT[failureCode].title}`
            : '';
          console.warn(`SaveZone engine answered ${failureStatus} for /stream (${failureCode || 'no code'})${failureWords}`);
          if (failureCode) debugLog('[SaveZone] Engine detail:', failureCode);
          const formatFailure = !!(PS && PS.isFormatErrorDetail(failureText));
          if (formatFailure) {
            setUserFacingErrorState({
              title: 'This video does not offer the selected audio format',
              message: 'SaveZone asked for your saved audio format, this video does not have it, and the default format did not work either.',
              hint: 'Pick a different quality in the player, or switch back to normal video playback.'
            });
          } else if (failureStatus === 401 || failureStatus === 403) {
            setUserFacingErrorState({
              title: 'SaveZone could not connect securely',
              message: 'The local SaveZone engine rejected this request before it could load audio.',
              hint: 'Reload the page or restart the local engine, then try again.'
            });
          } else if (failureStatus >= 500) {
            setUserFacingErrorState({
              title: 'The local audio engine had a problem',
              message: 'SaveZone reached the local engine, but it failed while preparing this stream.',
              hint: 'Wait a moment and try again. If it keeps happening, restart the local engine.'
            });
          } else {
            setUserFacingErrorState({
              title: 'Audio mode could not start',
              message: 'SaveZone could not prepare the audio stream for this video.',
              hint: 'Try again, or switch back to normal video playback.'
            });
          }
          // A server error must be readable, but readable is not the same as
          // raw: the card is built from the code when there is one, and from a
          // cleaned sentence otherwise. The raw body never becomes the message.
          if (!formatFailure && lastUserFacingError) {
            let detail = '';
            try {
              const parsed = JSON.parse(failureText);
              detail = typeof parsed.detail === 'string' ? parsed.detail : '';
            } catch (_) { detail = ''; }
            const described = describeEngineFailure(failureStatus, detail || failureText);
            lastUserFacingError.title = described.title;
            lastUserFacingError.message = described.message;
            lastUserFacingError.hint = described.hint;
            if (described.action) lastUserFacingError.action = described.action;
            showPlayerFailure(lastUserFacingError);
          }
          return null;
        }
      }

      const contentType = response.headers.get('content-type') || '';
      if (!contentType.includes('application/json')) {
        console.warn(`Server returned non-JSON content type: ${contentType}`);
        setUserFacingErrorState({
          title: 'SaveZone received an unexpected response',
          message: 'The local engine answered, but not with the audio data SaveZone expected.',
          hint: 'Try again. If it keeps happening, restart the local engine.'
        });
        return null;
      }

      const data = await response.json();
      if (!data.url) return null;

      return {
        // Use the engine proxy. Browser site-local-network permissions
        // can still apply to the HTML audio element on YouTube.
        url: data.play_url || data.url,
        title: data.title,
        artist: data.artist,
        duration: data.duration,
        bitrate: data.bitrate,
        formats: data.formats,
        currentFormatId: data.current_format_id,
        audioLanguages: data.audio_languages || []
      };
    } catch (error) {
      if (error.name === 'AbortError') {
        if (didTimeout) {
          console.warn('Stream fetch timed out after 60s. Server may be slow or busy.');
          setUserFacingErrorState({
            title: 'Loading audio took too long',
            message: 'SaveZone waited for the local engine, but the stream did not become ready in time.',
            hint: 'Check your connection or let the engine finish warming up, then try again.'
          });
        }
      } else if (/extension context invalidated|message port closed|receiving end does not exist|context invalidated/i.test(String(error && error.message))) {
        // The extension was reloaded or updated while this tab stayed open.
        // The engine is fine and a reload of the page is the whole fix.
        console.warn('SaveZone was reloaded; this page needs one refresh to reconnect.');
        setUserFacingErrorState({ ...ENGINE_FAILURE_TEXT.EXTENSION_STALE, code: 'EXTENSION_STALE' });
      } else if (error.name === 'TypeError' && error.message.includes('JSON')) {
        console.warn('Server returned non-JSON response. Check server logs.');
        setUserFacingErrorState({
          title: 'SaveZone received unreadable data',
          message: 'The local engine responded with data SaveZone could not parse.',
          hint: 'Try again. If it keeps happening, check the local engine logs.'
        });
      } else {
        console.warn('Failed to fetch from local yt-dlp proxy:', error.name, error.message);
        setUserFacingErrorState({
          title: 'SaveZone could not reach the local engine',
          message: 'The engine that plays YouTube through SaveZone is not running.',
          hint: IS_WINDOWS_PLATFORM
            ? 'Start it with launchers/windows/START_SaveZone.cmd in the SaveZone folder, then try again.'
            : 'Start it with ./launchers/linux/run_engine.sh in the SaveZone folder, then try again.'
        });
      }
      clearTimeout(timeout);
      if (error.name !== 'AbortError' || didTimeout) {
        console.warn('Make sure the Python server is running on port 18743!');
      }
      return null;
    } finally {
      if (timeout) clearTimeout(timeout);
    }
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

  function createPlayerContainer() {
    if (playerContainer) return;

    playerContainer = document.createElement('div');
    playerContainer.id = 'yt-audio-player-container';
    setHTML(playerContainer, `
      <style>
        #yt-audio-player-container {
          --player-opacity: 1;
          position: fixed;
          bottom: 24px;
          right: 24px;
          z-index: 999999;
          font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
          opacity: var(--player-opacity);
        }

        .yt-audio-player {
          --ytap-bg: #192134;
          --ytap-bg-elevated: #1E293B;
          --ytap-border: rgba(255,255,255,0.06);
          --ytap-text: #F0F4FF;
          --ytap-text-secondary: #94A3B8;
          --ytap-text-muted: #64748B;
          --ytap-accent: #2563EB;
          --ytap-accent-glow: rgba(37,99,235,0.28);
          --ytap-radius: 14px;
          --ytap-ease: cubic-bezier(0.16, 1, 0.3, 1);

          background: var(--ytap-bg);
          border: 1px solid var(--ytap-border);
          border-radius: var(--ytap-radius);
          padding: 10px;
          width: 300px;
          box-shadow: 0 8px 32px rgba(0,0,0,0.5);
          color: var(--ytap-text);
          animation: ytap-slide-up 0.3s ease-out;
          display: flex;
          flex-direction: column;
          gap: 8px;
        }

        @keyframes ytap-slide-up {
          from { opacity: 0; transform: translateY(12px); }
          to { opacity: 1; transform: translateY(0); }
        }

        .yt-audio-player.is-loading {
          opacity: 0.6;
          filter: grayscale(0.5);
          pointer-events: none;
        }

        .yt-audio-player.is-loading::after {
          content: "";
          position: absolute;
          top: 50%;
          left: 50%;
          width: 20px;
          height: 20px;
          margin: -10px 0 0 -10px;
          border: 2px solid rgba(255,255,255,0.1);
          border-top-color: var(--ytap-accent);
          border-radius: 50%;
          animation: ytap-spin 0.8s linear infinite;
        }

        @keyframes ytap-spin {
          to { transform: rotate(360deg); }
        }

        .ytap-spin {
          animation: ytap-spin 0.8s linear infinite;
        }

        .ytap-track-header {
          display: flex;
          align-items: center;
          gap: 8px;
        }

        .ytap-track-details {
          flex: 1;
          min-width: 0;
        }

        .ytap-track-title {
          font-size: 11px;
          font-weight: 600;
          line-height: 1.35;
          word-break: break-word;
          unicode-bidi: plaintext;
          text-align: start;
          margin-bottom: 4px;
        }

        .ytap-track-artist {
          font-size: 9px;
          color: var(--ytap-text-muted);
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
          unicode-bidi: plaintext;
          text-align: start;
        }

        .ytap-mute-btn {
          display: flex;
          align-items: center;
          justify-content: center;
          width: 28px;
          height: 28px;
          background: transparent;
          border: none;
          color: var(--ytap-text-muted);
          border-radius: 50%;
          cursor: pointer;
          transition: all 150ms ease;
          flex-shrink: 0;
          padding: 0;
        }

        .ytap-mute-btn:hover {
          background: rgba(255,255,255,0.08);
          color: var(--ytap-text);
        }

        .ytap-transport {
          display: flex;
          align-items: center;
          justify-content: center;
          gap: 14px;
        }

        .ytap-btn {
          display: flex;
          align-items: center;
          justify-content: center;
          width: 30px;
          height: 30px;
          background: transparent;
          border: none;
          color: var(--ytap-text-secondary);
          cursor: pointer;
          border-radius: 50%;
          transition: all 150ms var(--ytap-ease);
        }

        .ytap-btn:hover { background: rgba(255,255,255,0.08); }
        .ytap-btn:active { transform: scale(0.92); }

        .ytap-btn.play {
          width: 38px;
          height: 38px;
          background: var(--ytap-accent);
          color: white;
          box-shadow: 0 4px 16px var(--ytap-accent-glow);
        }

        .ytap-btn.play:hover {
          background: #1D4ED8;
          box-shadow: 0 6px 20px rgba(37,99,235,0.4);
        }

        .ytap-btn.play:active { transform: scale(0.95); }

        .ytap-btn svg {
          width: 18px;
          height: 18px;
          fill: none;
          stroke: currentColor;
          stroke-width: 2;
          stroke-linecap: round;
          stroke-linejoin: round;
        }

        .ytap-btn.play svg {
          width: 20px;
          height: 20px;
          fill: currentColor;
          stroke: none;
        }

        .ytap-progress-section {
          display: flex;
          flex-direction: column;
          gap: 3px;
          margin-top: 8px;
        }

        .ytap-progress-bar {
          position: relative;
          height: 4px;
          background: var(--ytap-bg-elevated);
          border-radius: 9999px;
          cursor: pointer;
          transition: height 150ms ease;
          direction: ltr;
        }

        .ytap-progress-bar:hover { height: 6px; }

        .ytap-progress-fill {
          position: absolute;
          top: 0;
          left: 0;
          height: 100%;
          background: linear-gradient(90deg, var(--ytap-accent), #3B82F6);
          border-radius: 9999px;
          width: 0%;
          transition: none;
        }

        .ytap-progress-thumb {
          position: absolute;
          top: 50%;
          right: -5px;
          width: 10px;
          height: 10px;
          background: white;
          border-radius: 50%;
          transform: translate(0, -50%) scale(0);
          transition: transform 150ms ease;
          box-shadow: 0 1px 4px rgba(0,0,0,0.3);
          pointer-events: none;
        }

        .ytap-progress-bar:hover .ytap-progress-thumb {
          transform: translate(-50%, -50%) scale(1);
        }

        .ytap-time {
          display: flex;
          justify-content: space-between;
          font-size: 9px;
          color: var(--ytap-text-muted);
          font-variant-numeric: tabular-nums;
        }

        .ytap-bottom-bar {
          display: flex;
          align-items: center;
          gap: 6px;
        }

        .ytap-volume {
          display: flex;
          align-items: center;
          gap: 4px;
          flex-shrink: 0;
        }

        .ytap-volume-icon {
          flex-shrink: 0;
          color: var(--ytap-text-muted);
        }

        .ytap-volume input[type="range"] {
          width: 72px;
          height: 3px;
          -webkit-appearance: none;
          appearance: none;
          border-radius: 9999px;
          outline: none;
          cursor: pointer;
          --vol-pct: 100%;
          background: linear-gradient(to right, var(--ytap-accent) var(--vol-pct), rgba(255,255,255,0.06) var(--vol-pct));
        }

        .ytap-volume input[type="range"]::-webkit-slider-thumb {
          -webkit-appearance: none;
          width: 10px;
          height: 10px;
          border-radius: 50%;
          background: var(--ytap-text-secondary);
          cursor: pointer;
        }

        .ytap-volume input[type="range"]::-webkit-slider-thumb:hover {
          background: white;
          transform: scale(1.2);
        }

        .ytap-volume {
          display: flex;
          align-items: center;
          gap: 4px;
          flex-shrink: 0;
        }

        .ytap-volume input[type="range"] {
          width: 72px;
          height: 3px;
          -webkit-appearance: none;
          appearance: none;
          border-radius: 9999px;
          outline: none;
          cursor: pointer;
          --vol-pct: 100%;
          background: linear-gradient(to right, var(--ytap-accent) var(--vol-pct), rgba(255,255,255,0.06) var(--vol-pct));
        }

        .ytap-volume input[type="range"]::-webkit-slider-thumb {
          -webkit-appearance: none;
          width: 10px;
          height: 10px;
          border-radius: 50%;
          background: var(--ytap-text-secondary);
          cursor: pointer;
        }

        .ytap-volume input[type="range"]::-webkit-slider-thumb:hover {
          background: white;
          transform: scale(1.2);
        }

        .ytap-track-header {
          display: flex;
          align-items: center;
          gap: 8px;
          cursor: move;
          user-select: none;
        }

        .ytap-hide {
          background: none;
          border: none;
          color: var(--ytap-text-muted);
          cursor: pointer;
          padding: 2px;
          border-radius: 50%;
          line-height: 1;
          flex-shrink: 0;
          transition: all 150ms ease;
          display: flex;
          align-items: center;
          justify-content: center;
        }

        .ytap-hide:hover {
          color: var(--ytap-text);
          background: rgba(255,255,255,0.08);
        }

        .yt-audio-player { position: relative; }

        .ytap-feedback {
          position: absolute;
          top: 8px;
          left: 50%;
          transform: translateX(-50%);
          background: var(--ytap-accent);
          color: #fff;
          font-size: 10px;
          font-weight: 600;
          padding: 3px 10px;
          border-radius: 999px;
          z-index: 3;
          pointer-events: none;
          white-space: nowrap;
          box-shadow: 0 2px 8px rgba(0,0,0,0.35);
        }

        @keyframes ytap-spin {
          from { transform: rotate(0deg); }
          to { transform: rotate(360deg); }
        }

        .ytap-spin svg { animation: ytap-spin 0.7s linear infinite; }

        .ytap-download { display: none; } /* Moved to native bar */

        .ytap-caption {
          margin: 8px 12px 0;
          padding: 6px 8px;
          border-radius: 8px;
          background: var(--ytap-bg-elevated);
          color: var(--ytap-text);
          font-size: 12px;
          line-height: 1.5;
          text-align: center;
          max-height: 4.6em;
          overflow: hidden;
        }
        .ytap-extras {
          display: flex;
          align-items: center;
          gap: 8px;
          margin: 8px 12px 10px;
        }
        .ytap-cc {
          background: var(--ytap-bg-elevated);
          border: 1px solid var(--ytap-border);
          color: var(--ytap-text-secondary);
          font-size: 10px;
          font-weight: 700;
          padding: 4px 9px;
          border-radius: 9999px;
          cursor: pointer;
        }
        .ytap-cc[aria-pressed="true"] {
          background: var(--ytap-accent);
          border-color: var(--ytap-accent);
          color: #fff;
        }
        .ytap-extras select {
          background: var(--ytap-bg-elevated);
          border: 1px solid var(--ytap-border);
          color: var(--ytap-text-secondary);
          font-size: 10px;
          font-weight: 600;
          padding: 4px 6px;
          border-radius: 9999px;
          outline: none;
          cursor: pointer;
        }
        .ytap-sleep-left {
          font-size: 10px;
          font-variant-numeric: tabular-nums;
          color: var(--ytap-text-secondary);
        }

        /* ── Light mode overrides ── */
        .yt-audio-player.light-mode {
          --ytap-bg: #FFFFFF;
          --ytap-bg-elevated: #EDF1FA;
          --ytap-border: rgba(0,0,0,0.08);
          --ytap-text: #0F172A;
          --ytap-text-secondary: #475569;
          --ytap-text-muted: #94A3B8;
          --ytap-accent-glow: rgba(37,99,235,0.12);
          box-shadow: 0 8px 32px rgba(0,0,0,0.12);
        }

        .yt-audio-player.light-mode .ytap-btn:hover {
          background: rgba(0,0,0,0.06);
        }

        .yt-audio-player.light-mode .ytap-mute-btn:hover {
          background: rgba(0,0,0,0.06);
          color: var(--ytap-text);
        }

        .yt-audio-player.light-mode .ytap-hide:hover {
          background: rgba(0,0,0,0.06);
        }

        .yt-audio-player.light-mode .ytap-volume input[type="range"] {
          background: linear-gradient(to right, var(--ytap-accent) var(--vol-pct), rgba(15,23,42,0.08) var(--vol-pct));
        }
      </style>
        <div class="yt-audio-player light-mode">
        <!-- Track info -->
        <div class="ytap-track-header">
          <div class="ytap-track-details">
            <div class="ytap-track-title">No track loaded</div>
            <div class="ytap-track-artist">Waiting...</div>
          </div>
          <button class="ytap-hide" id="yt-copy" title="Copy video link + title">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>
              <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>
            </svg>
          </button>
          <button class="ytap-hide" id="yt-refresh" title="Refresh">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>
            </svg>
          </button>
          <button class="ytap-hide" id="yt-hide" title="Hide Player">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>

        <!-- Transport -->
        <div class="ytap-transport">
          <button class="ytap-btn" id="yt-rewind" aria-label="Back 10s">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/>
            </svg>
          </button>
          <button class="ytap-btn play" id="yt-play" aria-label="Play/Pause">
            <svg class="icon-play" viewBox="0 0 24 24">
              <polygon points="5 3 19 12 5 21 5 3"/>
            </svg>
            <svg class="icon-pause" viewBox="0 0 24 24" style="display:none;">
              <rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/>
            </svg>
          </button>
          <button class="ytap-btn" id="yt-forward" aria-label="Forward 10s">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>
            </svg>
          </button>
        </div>

        <!-- Progress -->
        <div class="ytap-progress-section">
          <div class="ytap-progress-bar">
            <div class="ytap-progress-fill">
              <div class="ytap-progress-thumb"></div>
            </div>
          </div>
          <div class="ytap-time">
            <span class="ytap-time-current">0:00</span>
            <span class="ytap-time-total">0:00</span>
          </div>
        </div>

        <!-- Bottom bar: volume -->
        <div class="ytap-bottom-bar">
          <div class="ytap-volume">
            <button class="ytap-mute-btn" id="yt-mute" title="Mute / Unmute">
              <svg class="ytap-volume-on-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>
                <path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>
              </svg>
              <svg class="ytap-volume-off-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:none;">
                <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>
                <line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/>
              </svg>
            </button>
            <input type="range" min="0" max="100" value="100" id="yt-volume" aria-label="Volume">
          </div>
        </div>

        <!-- Captions + sleep timer -->
        <div class="ytap-caption" id="yt-caption" dir="auto" style="display:none;"></div>
        <div class="ytap-extras">
          <button class="ytap-cc" id="yt-cc" aria-pressed="false" title="Show captions">CC</button>
          <select id="yt-alang" aria-label="Audio language" title="Audio language" style="display:none;"></select>
          <select id="yt-sleep" aria-label="Sleep timer" title="Sleep timer">
            <option value="off">Sleep: off</option>
            <option value="15">15 min</option>
            <option value="30">30 min</option>
            <option value="45">45 min</option>
            <option value="60">1 hour</option>
            <option value="90">1.5 hours</option>
            <option value="120">2 hours</option>
            <option value="end">End of video</option>
          </select>
          <span class="ytap-sleep-left" id="yt-sleep-left"></span>
        </div>
      </div>
    `);

    document.body.appendChild(playerContainer);

    // Apply stored opacity if any
    if (window._savedOpacity && window._savedOpacity < 1) {
      playerContainer.style.setProperty('--player-opacity', window._savedOpacity);
      window._savedOpacity = null;
    }

    // Apply stored theme immediately
    safeStorageGet('yt_theme', (result) => {
      const player = playerContainer.querySelector('.yt-audio-player');
      if (player) player.classList.toggle('light-mode', result.yt_theme !== 'dark');
    });

    // ── Apply stored position (viewport-relative, clamped on screen) ──
    safeStorageGet('miniplayerPos', (result) => {
      if (result.miniplayerPos) restoreMiniplayerPosition(result.miniplayerPos);
    });
    // Window resize covers page zoom too (zoom changes the CSS-pixel viewport).
    if (!window._szMiniplayerAnchored) {
      window._szMiniplayerAnchored = true;
      window.addEventListener('resize', () => repositionMiniplayer('resize'));
      document.addEventListener('fullscreenchange', () => repositionMiniplayer('fullscreen'));
      document.addEventListener('webkitfullscreenchange', () => repositionMiniplayer('fullscreen'));
    }

    attachPlayerEvents();

    // Initialize toggle UI to match current state
    if (typeof window._updateMiniplayerToggle === 'function') {
      window._updateMiniplayerToggle(isEnabled);
    }
    // Ensure range visual fill (--vol-pct) is initialized to the real current volume.
    syncVolumeFromNativeVideo(false);
    syncPlaybackSpeedControls();

    return playerContainer;
  }

  function updatePlayIcon(playing) {
    document.querySelectorAll('#yt-play .icon-play').forEach(el => {
      if (el) el.style.display = playing ? 'none' : 'block';
    });
    document.querySelectorAll('#yt-play .icon-pause').forEach(el => {
      if (el) el.style.display = playing ? 'block' : 'none';
    });
  }

  // Apply a dubbed-audio language choice: store it, drop the explicit
  // quality format (it belongs to the previous language), and reload the
  // current video keeping the playback position.
  function applyAudioLang(lang) {
    preferredAudioLang = lang || null;
    if (hasExtensionContext()) {
      persistSetting({ preferredAudioLang: preferredAudioLang });
      try {
        chrome.storage.local.remove('preferredFormatId');
      } catch (error) {
        debugLog('[SaveZone] could not drop the saved format', error && error.name);
      }
    }
    if (isEnabled) {
      // Force reload with an explicit id: processCurrentVideo() without arguments
      // early-returns when loadingVideoId is stale (e.g. after a failed load),
      // which would silently drop the language switch.
      const reloadId = getVideoId();
      if (!reloadId) return;
      pendingResumeTime = audioElement ? audioElement.currentTime : 0;
      currentVideoId = null; // force reload detection
      processCurrentVideo(true, reloadId);
    }
  }

  function audioLangName(code) {
    if (!code) return 'Original';
    try {
      const dn = new Intl.DisplayNames(['en'], { type: 'language' });
      return dn.of(String(code).replace('_', '-')) || code;
    } catch (e) {
      return code;
    }
  }

  function attachPlayerEvents() {
    const playBtn = document.getElementById('yt-play');
    const hideBtn = document.getElementById('yt-hide');
    const progress = document.querySelector('.ytap-progress-bar');
    const volume = document.getElementById('yt-volume');
    const rewindBtn = document.getElementById('yt-rewind');
    const forwardBtn = document.getElementById('yt-forward');
    const muteBtn = document.getElementById('yt-mute');
    const volumeOnIcon = document.querySelector('.ytap-volume-on-icon');
    const volumeOffIcon = document.querySelector('.ytap-volume-off-icon');
    let prevVolume = 100;

    if (hideBtn) {
      hideBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (playerContainer) {
          playerContainer.remove();
          playerContainer = null;
        }
      });
    }

    // Copy video link + title (same behaviour as the popup button)
    const copyBtn = document.getElementById('yt-copy');
    const refreshBtn = document.getElementById('yt-refresh');

    function showPlayerFeedback(text) {
      if (!playerContainer) return;
      let pill = playerContainer.querySelector('.ytap-feedback');
      if (!pill) {
        pill = document.createElement('span');
        pill.className = 'ytap-feedback';
        pill.style.display = 'none';
        const inner = playerContainer.querySelector('.yt-audio-player') || playerContainer;
        inner.appendChild(pill);
      }
      pill.textContent = text;
      pill.style.display = 'block';
      clearTimeout(showPlayerFeedback._t);
      showPlayerFeedback._t = setTimeout(() => { pill.style.display = 'none'; }, 1600);
    }

    if (copyBtn) {
      copyBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const videoId = getVideoId();
        if (!videoId) { showPlayerFeedback('No video'); return; }
        const url = 'https://www.youtube.com/watch?v=' + videoId;
        let title = (currentAudioInfo && currentAudioInfo.title) || '';
        if (!title) title = (document.title || '').replace(/\s*-\s*YouTube\s*$/, '').trim();
        const text = title ? `${title}\n${url}` : url;
        const done = () => { window._szLastCopied = text; showPlayerFeedback('Copied!'); };
        const fallbackCopy = () => {
          const ta = document.createElement('textarea');
          ta.value = text;
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          try { document.execCommand('copy'); done(); }
          catch (err) { showPlayerFeedback('Copy failed'); }
          ta.remove();
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          // clipboard.writeText can stay pending forever when the document is
          // not focused (permission 'granted' is not enough). Race it against
          // a timeout so the textarea fallback still runs and the user always
          // gets feedback.
          let settled = false;
          const guard = setTimeout(() => {
            if (!settled) { settled = true; fallbackCopy(); }
          }, 1500);
          navigator.clipboard.writeText(text).then(
            () => { if (!settled) { settled = true; clearTimeout(guard); done(); } },
            () => { if (!settled) { settled = true; clearTimeout(guard); fallbackCopy(); } }
          );
        } else {
          fallbackCopy();
        }
      });
    }

    if (refreshBtn) {
      refreshBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        refreshBtn.classList.add('ytap-spin');
        const done = () => refreshBtn.classList.remove('ytap-spin');
        const videoId = getVideoId();
        if (!videoId) { done(); showPlayerFeedback('No video'); return; }
        refreshCurrentVideo('manual-refresh')
          .then((ok) => { done(); showPlayerFeedback(ok === false ? 'No video' : 'Refreshed'); })
          .catch(() => { done(); showPlayerFeedback('Still failing'); });
      });
    }

    function togglePlayback() {
      if (!audioElement) return;
      if (audioElement.paused) {
        playMedia(audioElement, 'miniplayer-toggle').catch(e => debugLog('Play failed:', e && e.name));
      } else {
        pauseMedia(audioElement, 'miniplayer-toggle');
      }
    }

    if (playBtn) playBtn.addEventListener('click', togglePlayback);
    wireExtras();

    const alangSelect = document.getElementById('yt-alang');
    if (alangSelect) {
      alangSelect.addEventListener('change', () => {
        applyAudioLang(alangSelect.value || null);
        showPlayerFeedback('Audio: ' + audioLangName(alangSelect.value || null));
      });
    }

    // ── Drag Logic ──
    // NOTE: initialX/initialY/xOffset/yOffset deliberately use the module-level
    // vars restored from chrome.storage so the first drag continues from the
    // saved position instead of snapping back to 0,0.
    const header = playerContainer.querySelector('.ytap-track-header');
    let isDragging = false;
    let currentX;
    let currentY;

    if (header) {
      header.addEventListener('mousedown', dragStart);
      document.addEventListener('mousemove', drag);
      document.addEventListener('mouseup', dragEnd);
    }

    function dragStart(e) {
      if (e.target.closest('button')) return; // Don't drag if clicking buttons
      initialX = e.clientX - xOffset;
      initialY = e.clientY - yOffset;
      isDragging = true;
    }

    function drag(e) {
      if (isDragging) {
        e.preventDefault();
        currentX = e.clientX - initialX;
        currentY = e.clientY - initialY;
        xOffset = currentX;
        yOffset = currentY;
        setMiniplayerTranslate(currentX, currentY, playerContainer);
      }
    }

    function dragEnd() {
      if (!isDragging) return;
      initialX = currentX;
      initialY = currentY;
      isDragging = false;
      // Never leave the player half off the screen, and remember the place
      // relative to the viewport so a resize keeps it there.
      clampMiniplayerOnScreen();
      persistMiniplayerPosition();
    }

    if (progress) progress.addEventListener('click', (e) => {
      if (!audioElement || !isFinite(audioElement.duration)) return;
      const rect = progress.getBoundingClientRect();
      const pos = (e.clientX - rect.left) / rect.width;
      audioElement.currentTime = Math.max(0, Math.min(pos * audioElement.duration, audioElement.duration));
    });

    if (volume) volume.addEventListener('input', (e) => {
      if (!audioElement) return;
      const val = parseInt(e.target.value);
      prevVolume = val;
      volume.style.setProperty('--vol-pct', val + '%');
      audioElement.volume = val / 100;
      // Unmute when adjusting volume
      if (audioElement.muted) {
        audioElement.muted = false;
        if (volumeOnIcon) volumeOnIcon.style.display = 'block';
        if (volumeOffIcon) volumeOffIcon.style.display = 'none';
      }
      // Sync popup slider
      safeSend({ type: 'VOLUME_SYNCED_FROM_YT', volume: val });
    });

    if (rewindBtn) rewindBtn.addEventListener('click', () => {
      if (!audioElement || !isFinite(audioElement.currentTime)) return;
      audioElement.currentTime = Math.max(0, audioElement.currentTime - 10);
    });

    if (forwardBtn) forwardBtn.addEventListener('click', () => {
      if (!audioElement || !isFinite(audioElement.duration) || !isFinite(audioElement.currentTime)) return;
      audioElement.currentTime = Math.min(audioElement.duration, audioElement.currentTime + 10);
    });

    if (muteBtn) {
      muteBtn.addEventListener('click', () => {
        if (!audioElement) return;
        audioElement.muted = !audioElement.muted;
        if (audioElement.muted) {
          prevVolume = Math.round(audioElement.volume * 100);
          audioElement.volume = 0;
          if (volume) {
            volume.value = 0;
            volume.style.setProperty('--vol-pct', '0%');
          }
          safeSend({ type: 'VOLUME_SYNCED_FROM_YT', volume: 0 });
        } else {
          audioElement.volume = prevVolume / 100;
          if (volume) {
            volume.value = prevVolume;
            volume.style.setProperty('--vol-pct', prevVolume + '%');
          }
          safeSend({ type: 'VOLUME_SYNCED_FROM_YT', volume: prevVolume });
        }
        if (volumeOnIcon) volumeOnIcon.style.display = audioElement.muted ? 'none' : 'block';
        if (volumeOffIcon) volumeOffIcon.style.display = audioElement.muted ? 'block' : 'none';
      });
    }
  }

  function updateMediaSession(streamData) {
    if ('mediaSession' in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: streamData.title,
        artist: streamData.artist || 'YouTube',
        artwork: [
          { src: `https://i.ytimg.com/vi/${currentVideoId}/hqdefault.jpg`, sizes: '480x360', type: 'image/jpeg' }
        ]
      });

      navigator.mediaSession.setActionHandler('play', () => {
        playMedia(audioElement, 'media-session-play').catch(e => debugLog('Play failed:', e && e.name));
      });
      navigator.mediaSession.setActionHandler('pause', () => {
        pauseMedia(audioElement, 'media-session-pause');
      });
      navigator.mediaSession.setActionHandler('seekbackward', () => {
        if (audioElement) audioElement.currentTime = Math.max(0, audioElement.currentTime - 10);
      });
      navigator.mediaSession.setActionHandler('seekforward', () => {
        if (audioElement) audioElement.currentTime = Math.min(audioElement.duration, audioElement.currentTime + 10);
      });
    }
  }

  // If the offscreen audio path fails before any audio loaded, retry once with a
  // normal page-level <audio> element so one path failing does not end playback.
  function fallBackToPageAudio(audioEl) {
    if (!audioEl || !audioEl.isRemote) return false;
    if (remoteFallbackTried) return !useRemoteAudio; // already switching

    remoteFallbackTried = true;
    useRemoteAudio = false;
    try {
      setIsLoading(true);
      pendingResumeTime = audioEl.currentTime || 0;
      loadingVideoId = currentVideoId;
      scheduleVideoRetry(currentVideoId, 300, navigationRequestToken, activeSession?.sessionId);
      return true;
    } catch (e) {
      return false;
    }
  }

  // Set audio source and seek to startTime reliably.
  // Rejects if the audio source fails to load.
  function setAudioSourceAndSeek(audioEl, url, startTime) {
    return new Promise((resolve, reject) => {
      // Same URL already loaded — just seek
      if (audioEl.dataset.currentUrl === url && audioEl.readyState >= 2) {
        if (startTime > 0) {
          audioEl.currentTime = startTime;
          audioEl.addEventListener('seeked', () => resolve(), { once: true });
        } else {
          resolve();
        }
        return;
      }

      audioEl.src = url;
      audioEl.dataset.currentUrl = url;

      // Guard: ensure only ONE of onLoaded/onError/timeout ever takes effect.
      // Without this, the timeout's audioEl.currentTime = startTime fires 5s later
      // and snaps the audio back to the original position even after user seeks.
      let settled = false;

      const onError = () => {
        if (settled) return;
        settled = true;
        audioEl.removeEventListener('loadedmetadata', onLoaded);
        audioEl.removeEventListener('error', onError);
        if (fallBackToPageAudio(audioEl)) {
          reject(Object.assign(new Error('Switching to page audio'), { fallback: true }));
          return;
        }
        const mediaCode = audioEl.error ? audioEl.error.code : 0;
        setUserFacingErrorState({
          title: 'The browser could not load audio',
          message: `Media error ${mediaCode}. The audio request failed or the format was not playable.`,
          hint: 'Keep START open, check local-network permission for YouTube, then run launchers/windows/SAVEZONE_REPORT.cmd if this continues.'
        });
        reject(new Error('Audio load failed (media code ' + mediaCode + ')'));
      };

      const onLoaded = () => {
        if (settled) return;
        settled = true;
        audioEl.removeEventListener('error', onError);
        audioEl.removeEventListener('loadedmetadata', onLoaded);
        if (startTime > 0) {
          audioEl.currentTime = startTime;
          audioEl.addEventListener('seeked', () => resolve(), { once: true });
        } else {
          resolve();
        }
      };

      audioEl.addEventListener('loadedmetadata', onLoaded);
      audioEl.addEventListener('error', onError);

      // Safety timeout — only acts if neither onLoaded nor onError fired
      setTimeout(() => {
        if (settled) return;
        settled = true;
        audioEl.removeEventListener('loadedmetadata', onLoaded);
        audioEl.removeEventListener('error', onError);
        if (audioEl.readyState >= 1) {
          if (startTime > 0) audioEl.currentTime = startTime;
          resolve();
        } else {
          if (fallBackToPageAudio(audioEl)) {
            reject(Object.assign(new Error('Switching to page audio'), { fallback: true }));
            return;
          }
          reject(new Error('Audio load timeout for: ' + url));
        }
      }, 15000);
    });
  }

  function isAdShowing() {
    const moviePlayer = document.getElementById('movie_player');
    if (!moviePlayer) return false;

    // In Brave, ad-related classes might persist even after ads are blocked
    // Only return true if we have strong evidence of actual ad playback
    const adOverlay = document.querySelector('.ytp-ad-player-overlay, .ytp-ad-text, .ad-showing');
    if (!adOverlay) return false;

    // Additional check: verify the ad overlay is actually visible/present
    const isVisible = adOverlay.offsetParent !== null || adOverlay.style.display !== 'none';
    if (!isVisible) return false;

    return true;
  }

  // Only updates DOM — never touches playback. Caller is responsible for play/pause.
  function updatePlayerUI(trackInfo) {
    if (!playerContainer) {
      playerContainer = document.getElementById('yt-audio-player-container');
    }
    if (!playerContainer) createPlayerContainer();
    playerContainer.style.display = 'block';

    const compactTitle = document.querySelector('.ytap-track-title');
    const artistEl = document.querySelector('.ytap-track-artist');
    const durationEl = document.querySelector('.ytap-time-total');

    if (compactTitle) compactTitle.textContent = trackInfo.title;
    if (artistEl) {
      artistEl.style.whiteSpace = '';
      artistEl.textContent = trackInfo.artist || 'YouTube';
    }
    if (durationEl) {
      durationEl.textContent = formatTimeShort(trackInfo.duration);
    }

    // Dubbed-audio language selector (hidden until the track info arrives)
    const alang = document.getElementById('yt-alang');
    if (alang && trackInfo.audioLanguages) {
      alang.innerHTML = '';
      const langs = trackInfo.audioLanguages;
      if (langs.length > 1) {
        langs.forEach(l => {
          const opt = document.createElement('option');
          opt.value = l.code || '';
          opt.textContent = audioLangName(l.code);
          alang.appendChild(opt);
        });
        alang.value = preferredAudioLang || '';
        alang.disabled = false;
        alang.title = 'Audio language';
      } else {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = 'Original only';
        alang.appendChild(opt);
        alang.value = '';
        alang.disabled = true;
        alang.title = 'This video has no dubbed audio tracks';
      }
      alang.style.display = 'block';
    }
  }

  function initAudioPlayer(streamData, startTime = 0, loadToken = navigationRequestToken, loadedVideoId = currentVideoId) {
    if (!streamData) return;

    // Pause native video to prevent playing both
    const nativePlayer = document.querySelector('video');
    if (nativePlayer && !nativePlayer.paused) {
      pauseMedia(nativePlayer, 'audio-mode-start');
    }

    // Always use a fresh element per same-tab transition attempt to avoid stale
    // listener behavior accumulating across navigations.
    if (audioElement) {
      releaseAudioElement(audioElement);
      audioElement = null;
    }

    if (!audioElement) {
      audioElement = (useRemoteAudio && root_RA) ? new root_RA.RemoteAudio() : new Audio();
      // Listeners must close over THIS element (el), not the mutable global —
      // events can fire after the element is released and audioElement nulled.
      const el = audioElement;
      // Do NOT set crossOrigin — it triggers CORS preflight that many YouTube CDN nodes reject
      syncVolumeFromNativeVideo(true);

      const sessionToken = loadToken;
      const sessionVideoId = loadedVideoId;

      // Wire all events first, THEN load src (so no events are missed)
      el.addEventListener('play', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        lastHeartbeatTime = el.currentTime;
        applyPlaybackSpeed(playbackSpeed, false);
        updatePlayIcon(true);
        safeSend({ type: 'TOGGLE_PLAY', isPlaying: true });

      });

      el.addEventListener('pause', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        updatePlayIcon(false);
        safeSend({ type: 'TOGGLE_PLAY', isPlaying: false });

      });

      el.addEventListener('canplay', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        setIsLoading(false);
      });
      el.addEventListener('waiting', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        setIsLoading(true);
      });
      el.addEventListener('stalled', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        setIsLoading(true);
      });

      el.addEventListener('playing', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        reconnectAttempts = 0;
        streamRetryCount = 0;
        setIsLoading(false);
        lastHeartbeatTime = el.currentTime;
        audioPlayInitiated = true;
        updateSessionStatus(SESSION_STATUS.PLAYING);
        updatePlayIcon(true);
        safeSend({ type: 'TOGGLE_PLAY', isPlaying: true });
        // Clear error overlay now that audio is successfully playing
        const errorOverlay = document.getElementById('yt-audio-error-overlay');
        if (errorOverlay) errorOverlay.remove();
        clearUserFacingErrorState();
      });

      el.addEventListener('seeking', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        lastHeartbeatTime = el.currentTime;
      });

      el.addEventListener('seeked', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        lastHeartbeatTime = el.currentTime;
      });

      el.addEventListener('timeupdate', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        const progress = getProgressSnapshot();
        renderMiniplayerProgress(progress);

        // Always track position regardless of isEnabled, so we can hand it off when toggling
        lastKnownAudioTime = progress.currentTime;
        const delta = progress.currentTime - lastHeartbeatTime;

        if (isEnabled) {
          // If it's a big jump (seeking) or negative (scrubbing back),
          // sync the heartbeat anchor without recording bandwidth/time.
          if (delta < 0 || delta > 2) {
            lastHeartbeatTime = progress.currentTime;
          } else if (delta >= 1) { // Normal playback increment
            safeSend({
              type: 'HEARTBEAT',
              seconds: Math.floor(delta),
              bitrate: streamData.bitrate
            });

            lastHeartbeatTime = progress.currentTime;
          }
        }
        broadcastProgressUpdate(progress);
        updateCaption(progress.currentTime);

      });

      el.addEventListener('ended', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        updatePlayIcon(false);
        onVideoEndedForSleep();
      });

      el.addEventListener('error', () => {
        if (sessionToken !== navigationRequestToken || getVideoId() !== sessionVideoId) return;
        // Teardown artifacts (cleared src) fire a phantom Empty-src error —
        // not a real playback failure. Ignore them.
        if (!el.getAttribute('src')) return;
        // The offscreen path already failed and a page-audio retry is scheduled.
        if (el.isRemote && (remoteFallbackTried ? !useRemoteAudio : (el.readyState === 0 && fallBackToPageAudio(el)))) return;
        const error = el.error;
        const msg = error ? `Code ${error.code}; Message: ${error.message}` : 'Unknown error event';
        console.error(`[SaveZone:Audio:${sessionToken}] Error | code=${error?.code || 'unknown'} | msg=${msg}`);

        if (isEnabled && currentVideoId && error && error.code >= 2) {
          if (reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
            reconnectAttempts++;
            const delay = BASE_RETRY_DELAY * Math.pow(2, reconnectAttempts - 1);
            debugLog(`[SaveZone:Audio:${sessionToken}] Mid-stream reconnect ${reconnectAttempts}/${MAX_RECONNECT_ATTEMPTS} in ${delay}ms`);
            const currentPos = el.currentTime;
            setIsLoading(true);
            pendingResumeTime = currentPos;
            loadingVideoId = currentVideoId;
            scheduleVideoRetry(currentVideoId, delay, navigationRequestToken, activeSession?.sessionId);
          } else {
            debugLog(`[SaveZone:Audio:${sessionToken}] Max mid-stream reconnects exhausted`);
            setIsLoading(false);
            logSessionError(
              'playback-interrupted',
              'Playback was interrupted',
              'SaveZone lost the current audio stream and could not reconnect.',
              'Try again, or switch back to normal video playback.'
            );
            updateSessionStatus(SESSION_STATUS.ERROR);
            showConnectionError();
          }
        }
      });

      setAudioSourceAndSeek(audioElement, streamData.url, startTime)
        .then(() => {
          if (!isEnabled || getVideoId() !== loadedVideoId || loadToken !== navigationRequestToken) {
            return;
          }
          setIsLoading(false);
          updateSessionStatus(SESSION_STATUS.READY);
          updatePlayerUI(streamData);
          safeStorageGet(['autoplayEnabled'], (result) => {
            if (!isEnabled || getVideoId() !== loadedVideoId || loadToken !== navigationRequestToken) return;
            if (result.autoplayEnabled !== false) {
              playMedia(audioElement, 'autoplay').catch(e => debugLog('Audio autoplay failed:', e && e.name));
            } else {
              pauseMedia(audioElement, 'autoplay-disabled');
            }
          });
        })
        .catch(e => {
          if (loadToken !== navigationRequestToken) return;
          if (e && e.fallback) return;
          setIsLoading(false);
          debugLog('Audio source load failed:', e.message);
          logSessionError(
            'audio-load-failed',
            'Audio file could not be opened',
            'SaveZone received a stream URL, but playback could not start for this video.',
            'Try again, or switch back to normal video playback.'
          );
          updateSessionStatus(SESSION_STATUS.ERROR);
          showConnectionError();
        });
    }

    updateMediaSession(streamData);
    updatePlayerUI(streamData);

    safeSend({
      type: 'SET_AUDIO',
      audioUrl: streamData.url,
      videoId: loadedVideoId,
      title: streamData.title,
      artist: streamData.artist,
      duration: streamData.duration,
      bitrate: streamData.bitrate,
      formats: streamData.formats,
      currentFormatId: streamData.currentFormatId,
      audioLanguages: streamData.audioLanguages || []
    });

    onCaptionTrackChange(loadedVideoId);

    // Register this tab as having active audio
    safeSend({
      type: 'REGISTER_AUDIO_TAB',
      videoId: loadedVideoId,
      title: streamData.title
    });
  }

  function scheduleVideoRetry(videoId, delay, token, sessionId) {
    clearPendingNavigationRetry();
    pendingNavigationRetry = setTimeout(() => {
      if (!isCurrentNavigation(token, videoId, sessionId)) return;
      processCurrentVideo(true, videoId);
    }, delay);
  }

  async function processCurrentVideo(forceReload = false, explicitVideoId = null) {
    audioPlayInitiated = false;
    debugLog(`[SaveZone:DEBUG] processCurrentVideo called: forceReload=${forceReload}, explicitVideoId=${explicitVideoId}, isEnabledResolved=${isEnabledResolved}, isEnabled=${isEnabled}, currentStreamState=${activeSession?.streamRequestState}`);

    // Guard: capture session ID at start, check if still valid before proceeding
    let initialSessionId = activeSession?.sessionId;
    if (!initialSessionId && isEnabledResolved && isEnabled) {
      const session = ensureSessionForVideo(explicitVideoId || getVideoId(), SESSION_TRIGGER.MANUAL_RETRY);
      initialSessionId = session?.sessionId;
    }
    if (!initialSessionId) {
      debugLog('[SaveZone:DEBUG] processCurrentVideo: no active session, returning');
      return;
    }

    if (!isEnabledResolved) {
      debugLog('[SaveZone:DEBUG] processCurrentVideo: isEnabledResolved=false, scheduling retry');
      setTimeout(() => processCurrentVideo(forceReload, explicitVideoId), 50);
      return;
    }
    if (!isEnabled) {
      // The flag in memory can be stale: a stray GLOBAL_STATE_CHANGED, a
      // per-tab override left behind, or a storage write that landed after the
      // page read it. Refusing here is what made a video "refuse to work"
      // while the switch was actually on, so ask storage once before giving up.
      let stillDisabled = true;
      try {
        const prefs = await safeStorageGetAsync(['extensionEnabled']);
        if (prefs && prefs.extensionEnabled === true) {
          isEnabled = true;
          stillDisabled = false;
        }
      } catch (e) { /* treat as disabled */ }
      if (stillDisabled) {
        debugLog('[SaveZone:DEBUG] processCurrentVideo: isEnabled=false, returning');
        setIsLoading(false);
        return;
      }
      debugLog('[SaveZone:DEBUG] processCurrentVideo: isEnabled was stale, continuing');
    }

    const videoId = explicitVideoId || getVideoId();

    debugLog(`[SaveZone:DEBUG] processCurrentVideo: videoId=${videoId}`);

    if (!videoId) {
      invalidateNavigationRequest();
      currentVideoId = null;
      currentAudioInfo = null;
      setIsLoading(false);
      removeAggressiveBlock();
      if (playerContainer) playerContainer.style.display = 'none';
      return;
    }

    if (!forceReload) {
      if (videoId === currentVideoId && !isLoading) {
        debugLog('[SaveZone:DEBUG] processCurrentVideo: returning early (videoId === currentVideoId && !isLoading)');
        return;
      }
      if (videoId === loadingVideoId) {
        debugLog('[SaveZone:DEBUG] processCurrentVideo: returning early (videoId === loadingVideoId)');
        return;
      }
      invalidateNavigationRequest();
    }

    const token = navigationRequestToken;

    // Guard: if a stream fetch is already in flight for THIS session, don't start another
    if (activeSession?.streamRequestState === SESSION_STREAM_STATE.IN_FLIGHT) {
      debugLog(`[SaveZone:DEBUG] processCurrentVideo: stream already in flight (state=${activeSession.streamRequestState}), returning`);
      return;
    }

    loadingVideoId = videoId;
    setSessionStreamState(SESSION_STREAM_STATE.IN_FLIGHT);
    debugLog(`[SaveZone:DEBUG] processCurrentVideo: set streamState=IN_FLIGHT, sessionId=${activeSession?.sessionId}`);
    currentAudioInfo = null;
    cleanupNavigationArtifacts();
    setIsLoading(true);

    if (isAdShowing()) {
      debugLog(`[SaveZone:DEBUG] Ad showing, scheduling retry for session ${initialSessionId}`);
      if (playerContainer) playerContainer.style.display = 'none';
      removeAggressiveBlock();
      setIsLoading(false);
      scheduleVideoRetry(videoId, 1000, token, initialSessionId);
      return;
    }

    const nativePlayer = document.querySelector('video');
    const startTime = (pendingResumeTime > 0)
      ? pendingResumeTime
      : (nativePlayer ? nativePlayer.currentTime : 0);
    debugLog(`[SaveZone:DEBUG] startTime=${startTime}, pendingResumeTime=${pendingResumeTime}`);
    lastTransitionResumeTime = startTime;
    pendingResumeTime = 0;

    if (audioElement) {
      debugLog(`[SaveZone:DEBUG] Releasing existing audio element`);
      releaseAudioElement(audioElement);
      audioElement = null;
    }
    if (nativePlayer && !nativePlayer.paused) {
      debugLog(`[SaveZone:DEBUG] Pausing native player`);
      pauseMedia(nativePlayer, 'transition');
    }

    lastHeartbeatTime = startTime;
    applyAggressiveBlock();

    if (!chrome.runtime?.id) {
      debugLog(`[SaveZone:DEBUG] chrome.runtime.id missing, returning`);
      if (isCurrentNavigation(token, videoId, initialSessionId)) {
        loadingVideoId = null;
        setIsLoading(false);
        removeAggressiveBlock();
      }
      return;
    }

    debugLog(`[SaveZone:DEBUG] Awaiting storage for session ${initialSessionId}`);
    // A reloaded extension leaves this script without a context to read from.
    const prefs = await safeStorageGetAsync(['preferredFormatId', 'preferredAudioLang']);
    debugLog(`[SaveZone:DEBUG] Storage prefs loaded: ${JSON.stringify(prefs)}`);
    preferredAudioLang = prefs.preferredAudioLang || null;

    const isNavValid = isCurrentNavigation(token, videoId, initialSessionId);
    debugLog(`[SaveZone:DEBUG] After storage get, isCurrentNavigation=${isNavValid}, chrome.runtime?.id=${!!chrome.runtime?.id}`);

    if (!isNavValid || !chrome.runtime?.id) {
      debugLog(`[SaveZone:DEBUG] Navigation invalid or no runtime, returning. isNavValid=${isNavValid}, hasRuntime=${!!chrome.runtime?.id}`);
      if (activeSession?.sessionId === initialSessionId) {
        setIsLoading(false);
      }
      return;
    }
    const formatId = prefs.preferredFormatId || null;
    const audioLang = prefs.preferredAudioLang || null;

    // The storage read above awaits, and a YouTube navigation (or leaving audio
    // mode) releases the session while it runs. Reading through the global
    // afterwards threw "Cannot read properties of null (reading
    // 'requestController')" into the page console and dropped the request, so
    // this block holds the session it belongs to and stops when it is gone.
    const requestSession = activeSession;
    if (!requestSession) {
      debugLog('[SaveZone:DEBUG] Session released before the stream request; nothing to do');
      return;
    }
    // State changes belong to this session only. A newer session for another
    // video owns the global by now, and writing to it is how one tab's failure
    // showed up in the other.
    const setThisSessionStreamState = (state) => {
      if (activeSession === requestSession) setSessionStreamState(state);
    };

    debugLog(`[SaveZone:DEBUG] Creating AbortController for session ${initialSessionId}, token=${token}`);
    requestSession.requestController = new AbortController();
    setThisSessionStreamState(SESSION_STREAM_STATE.IN_FLIGHT);
    debugLog(`[SaveZone:Stream:${token}] Request start | videoId=${videoId} | formatId=${formatId || 'auto'}`);
    let streamData = null;
    try {
      debugLog(`[SaveZone:DEBUG] Awaiting fetchStreamUrl for session ${initialSessionId}`);
      streamData = await fetchStreamUrl(videoId, formatId, requestSession.requestController, audioLang);
      debugLog(`[SaveZone:DEBUG] fetchStreamUrl resolved, streamData=${streamData ? 'exists' : 'null'}`);
    } catch (error) {
      console.error(`[SaveZone:Stream:${token}] Request failed | videoId=${videoId} | error=${error.message}`);
      setThisSessionStreamState(SESSION_STREAM_STATE.FAILED);
      if (isCurrentNavigation(token, videoId, initialSessionId)) {
        loadingVideoId = null;
        setIsLoading(false);
        logSessionError(
          'engine-error',
          'Something unexpected interrupted audio mode',
          'SaveZone hit an internal error while preparing this video.',
          'Try again. If it keeps happening, refresh the page.'
        );
        updateSessionStatus(SESSION_STATUS.ERROR);
        showConnectionError();
      }
      requestSession.requestController = null;
      return;
    }

    const requestAborted = requestSession.requestController?.signal?.aborted === true;
    debugLog(`[SaveZone:DEBUG] Checking abort state: hasController=${!!requestSession.requestController}, aborted=${requestAborted}`);
    if (requestAborted) {
      debugLog(`[SaveZone:Stream:${token}] Request aborted | videoId=${videoId}`);
      setThisSessionStreamState(SESSION_STREAM_STATE.ABORTED);
      if (isCurrentNavigation(token, videoId, initialSessionId)) {
        loadingVideoId = null;
        setIsLoading(false);
      }
      return;
    }
    requestSession.requestController = null;
    setThisSessionStreamState(SESSION_STREAM_STATE.RESOLVED);
    debugLog(`[SaveZone:Stream:${token}] Request resolved | videoId=${videoId}`);

    if (!isCurrentNavigation(token, videoId, initialSessionId)) {
      debugLog(`[SaveZone:DEBUG] Stream resolved but navigation invalid, returning`);
      return;
    }

    if (streamData) {
      debugLog(`[SaveZone:DEBUG] Stream data received, initializing audio player for session ${initialSessionId}`);
      streamRetryCount = 0;
      currentVideoId = videoId;
      loadingVideoId = null;
      currentAudioInfo = streamData;
      clearUserFacingErrorState();
      updateSessionStatus(SESSION_STATUS.LOADING_AUDIO);
      showAudioOverlay(videoId);
      initAudioPlayer(streamData, startTime, token, videoId);
      setTimeout(() => {
        debugLog(`[SaveZone:DEBUG] setTimeout callback, checking session validity`);
        if (activeSession?.sessionId === initialSessionId && getVideoId() === videoId) {
          ensureNativeButtons(buttonInjectionRequestId);
        }
      }, 200);
    } else {
      debugLog(`[SaveZone:DEBUG] No stream data, scheduling retry`);
      removeAggressiveBlock();
      streamRetryCount++;
      if (streamRetryCount <= MAX_RETRIES && isCurrentNavigation(token, videoId, initialSessionId)) {
        const delay = BASE_RETRY_DELAY * Math.pow(2, streamRetryCount - 1);
        debugLog(`[SaveZone] Stream fetch failed, retry ${streamRetryCount}/${MAX_RETRIES} in ${delay}ms`);
        scheduleVideoRetry(videoId, delay, token, initialSessionId);
      } else if (isCurrentNavigation(token, videoId, initialSessionId)) {
        debugLog('[SaveZone] Max retries exhausted - showing error state');
        loadingVideoId = null;
        setIsLoading(false);
        logSessionError(
          'engine-unavailable',
          'Could not load audio stream',
          'SaveZone could not reach the local engine or receive a valid stream.',
          'Make sure the audio engine is running, then try again.'
        );
        updateSessionStatus(SESSION_STATUS.ERROR);
        showConnectionError();
      }
    }
  }



  safeAddListener(chrome.runtime && chrome.runtime.onMessage, (message, sender, sendResponse) => {
    if (message.type === 'GET_PAGE_URL') {
      // YouTube navigates without a reload; the tab URL the popup sees can lag
      // behind. The page itself always knows where it is.
      sendResponse({ url: location.href, title: document.title || '' });
      return true;
    } else if (message.type === 'REFRESH_VIDEO') {
      // The popup's refresh button: re-read this page's video and resolve it
      // again with fresh data, caches dropped.
      const videoId = getVideoId();
      refreshCurrentVideo('popup-refresh')
        .then((ok) => sendResponse({ refreshed: ok !== false, videoId }))
        .catch((err) => sendResponse({ refreshed: false, videoId, error: String(err && err.message || err) }));
      return true;
    } else if (message.type === 'PLAY') {
      if (audioElement && audioElement.paused) {
        playMedia(audioElement, 'popup-play').catch(e => debugLog('Play failed:', e && e.name));
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'PAUSE') {
      if (audioElement && !audioElement.paused) {
        pauseMedia(audioElement, 'popup-pause');
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SEEK') {
      if (audioElement && isFinite(audioElement.duration) && isFinite(message.position)) {
        audioElement.currentTime = Math.max(0, Math.min(message.position * audioElement.duration, audioElement.duration));
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SKIP') {
      if (audioElement && isFinite(audioElement.duration) && isFinite(audioElement.currentTime)) {
        audioElement.currentTime = Math.max(0, Math.min(audioElement.duration, audioElement.currentTime + message.delta));
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'VOLUME') {
      const vol = Math.max(0, Math.min(1, message.volume));
      if (audioElement) {
        audioElement.volume = vol;
        audioElement.muted = false;
      }
      // Sync to native YouTube video and its visible volume UI.
      setNativePlayerVolumeState(vol, false);
      // Sync mini player slider so it matches the popup
      const miniVolSlider = document.getElementById('yt-volume');
      if (miniVolSlider) {
        const pct = Math.round(vol * 100);
        miniVolSlider.value = pct;
        miniVolSlider.style.setProperty('--vol-pct', pct + '%');
      }
      const volOnIcon = document.querySelector('.ytap-volume-on-icon');
      const volOffIcon = document.querySelector('.ytap-volume-off-icon');
      const isMuted = vol === 0;
      if (volOnIcon) volOnIcon.style.display = isMuted ? 'none' : 'block';
      if (volOffIcon) volOffIcon.style.display = isMuted ? 'block' : 'none';
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SET_SPEED') {
      applyPlaybackSpeed(message.speed);
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SET_RTL_ENABLED') {
      applyRTL(message.enabled);
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SET_FOCUS_SETTING') {
      applyFocusStyles(message.key, message.enabled);
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SET_AUTOPLAY') {
      // Toggle YouTube's autoplay button
      const autoplayBtn = document.querySelector('.ytp-autonav-toggle-button');
      if (autoplayBtn) {
        // Get current state from the button's aria-label or data
        const isOn = autoplayBtn.getAttribute('aria-checked') === 'true';
        if ((message.enabled && !isOn) || (!message.enabled && isOn)) {
          autoplayBtn.click();
        }
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SET_OPACITY') {
      debugLog('[SET_OPACITY] Got opacity:', message.opacity);
      const playerContainer = document.getElementById('yt-audio-player-container');
      if (playerContainer) {
        playerContainer.style.setProperty('--player-opacity', message.opacity);
      } else {
        window._savedOpacity = message.opacity;
      }
      if (chrome.runtime?.id) {
        persistSetting({ miniplayerOpacity: message.opacity });
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SET_OVERLAY_STYLE') {
      updateOverlayStyle(message.style);
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'CHANGE_FORMAT') {
      if (isEnabled) {
        // Force refresh of the current video to grab the new format from server/storage.
        // Pass forceReload + explicit id so a stale loadingVideoId from a failed load
        // cannot silently drop the change.
        const reloadId = getVideoId();
        if (reloadId) {
          pendingResumeTime = audioElement ? audioElement.currentTime : 0;
          currentVideoId = null; // force reload detection
          processCurrentVideo(true, reloadId);
        }
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SET_AUDIO_LANG') {
      applyAudioLang(message.lang);
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'TOGGLE_FROM_POPUP') {
      const desiredEnabled = Boolean(message.enabled);
      if (desiredEnabled !== isEnabled) {
        const nativeToggleBtn = document.getElementById('ytap-native-toggle');
        if (nativeToggleBtn && typeof nativeToggleBtn.click === 'function') {
          nativeToggleBtn.click();
        } else {
          applyAudioModeState(desiredEnabled, 'popup-toggle-fallback');
        }
      } else if (typeof window._updateNativeToggle === 'function') {
        window._updateNativeToggle(desiredEnabled);
      }
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'SHORTCUT') {
      // The same actions as the visible buttons (#12).
      if (message.command === 'toggle-playback') {
        if (!audioElement) {
          sendResponse({ success: false });
          return true;
        }
        if (audioElement.paused) {
          playMedia(audioElement, 'shortcut')
            .catch(e => debugLog('Play failed:', e && e.name));
        } else {
          pauseMedia(audioElement, 'shortcut');
        }
        sendResponse({ success: true });
        return true;
      }
      if (message.command === 'toggle-savezone') {
        const desired = !isEnabled;
        const nativeToggleBtn = document.getElementById('ytap-native-toggle');
        if (nativeToggleBtn && typeof nativeToggleBtn.click === 'function') {
          nativeToggleBtn.click();
        } else {
          applyAudioModeState(desired, 'shortcut-toggle');
        }
        sendResponse({ success: true });
        return true;
      }
      sendResponse({ success: false });
      return true;
    } else if (message.type === 'STATE_CHANGED') {
      debugLog('[CONTENT] STATE_CHANGED received:', message.enabled);
      applyAudioModeState(message.enabled, 'popup-toggle');
      sendResponse({ success: true });
      return true;
    } else if (message.type === 'GET_STATUS') {
      const response = {
        audioUrl: audioElement?.src || null,
        isPlaying: audioPlayInitiated && !audioElement?.paused,
        title: currentAudioInfo?.title || document.querySelector('.yt-audio-player-title')?.textContent || 'YouTube Audio',
        artist: currentAudioInfo?.artist || document.querySelector('.yt-audio-player-info')?.textContent || '',
        formats: currentAudioInfo?.formats || [],
        currentFormatId: currentAudioInfo?.currentFormatId || null,
        audioLanguages: currentAudioInfo?.audioLanguages || [],
        audioLang: preferredAudioLang || null,
        videoId: currentVideoId,
        isLoading: isLoading,
        isEnabled: isEnabled,
        currentSpeed: playbackSpeed,
        volume: getEffectiveVolumePercent()
      };
      debugLog('Sending status response to popup:', response);
      sendResponse(response);
    } else if (message.type === 'TOGGLE_PLAYER') {
      if (!isEnabled) {
        sendResponse({ success: false });
        return true;
      }
      if (playerContainer) {
        playerContainer.style.display = playerContainer.style.display === 'none' ? 'block' : 'none';
      } else {
        createPlayerContainer();
      }
      sendResponse({ success: true });
    } else if (message.type === 'GLOBAL_STATE_CHANGED') {
      const tabOverride = sessionStorage.getItem('ytap_enabled');
      // Only update if this tab doesn't have a manual override
      if (tabOverride === null) {
        debugLog('[CONTENT] Global state updated, applying to tab:', message.enabled);
        if (isEnabled !== message.enabled) {
          handleStateChange(message.enabled);
        }
      }
      sendResponse({ success: true });
    }
    return true;
  });

  debugLog('SaveZone extension loaded');

  // Live-sync theme with popup toggle
  safeAddListener(chrome.storage && chrome.storage.onChanged, (changes) => {
      if (!hasExtensionContext()) return;
      if (changes.yt_theme) {
        const isLight = changes.yt_theme.newValue !== 'dark';
        const player = document.querySelector('.yt-audio-player');
        if (player) player.classList.toggle('light-mode', isLight);
      }
      if (changes.rtlTitleEnabled) {
        applyRTL(changes.rtlTitleEnabled.newValue !== false);
      }
      const focusKeys = ['hideComments', 'hideSidebar', 'hideEndScreen', 'hideShorts'];
      focusKeys.forEach(key => {
        if (changes[key]) {
          applyFocusStyles(key, changes[key].newValue === true);
        }
      });
  });
})();
