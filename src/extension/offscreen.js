/* Holds the real audio elements for SaveZone. Runs in the extension origin. */
'use strict';
const EVENTS = ['play', 'pause', 'canplay', 'waiting', 'stalled', 'playing', 'seeking',
  'seeked', 'timeupdate', 'ended', 'error', 'loadedmetadata', 'durationchange'];
const elements = new Map();

function snapshot(el) {
  return {
    currentTime: el.currentTime,
    duration: Number.isFinite(el.duration) ? el.duration : null,
    paused: el.paused,
    readyState: el.readyState,
    error: el.error ? { code: el.error.code, message: el.error.message || '' } : null
  };
}

function destroy(id) {
  const el = elements.get(id);
  if (!el) return;
  try { el.pause(); el.removeAttribute('src'); el.load(); } catch (e) { /* ignore */ }
  elements.delete(id);
}

function create(id, d) {
  destroy(id);
  const el = new Audio();
  el.preload = 'auto';
  for (const ev of EVENTS) {
    el.addEventListener(ev, () => {
      if (elements.get(id) !== el) return;
      if (ev === 'error' && !el.getAttribute('src')) return;
      chrome.runtime.sendMessage({ type: 'RA_EVT', id, event: ev, state: snapshot(el) }).catch(() => {});
    });
  }
  elements.set(id, el);
  el.volume = typeof d.volume === 'number' ? d.volume : 1;
  el.muted = !!d.muted;
  el.playbackRate = d.playbackRate || 1;
  const start = Number(d.currentTime) || 0;
  if (start > 0) el.addEventListener('loadedmetadata', () => { el.currentTime = start; }, { once: true });
  el.src = d.src;
  return el;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || msg.target !== 'offscreen') return false;
  const id = msg.id;
  try {
    if (msg.op === 'probe') { sendResponse({ ok: true }); return false; }
    if (msg.op === 'destroy') { destroy(id); sendResponse({ ok: true }); return false; }
    if (msg.op === 'destroyPrefix') {
      // `except` lets a new source take a tab over without killing itself.
      for (const k of Array.from(elements.keys())) {
        if (!k.startsWith(msg.prefix)) continue;
        if (msg.except && k === msg.except) continue;
        destroy(k);
      }
      sendResponse({ ok: true }); return false;
    }
    if (msg.op === 'src') { create(id, msg); sendResponse({ ok: true }); return false; }
    const el = elements.get(id);
    if (!el) { sendResponse({ ok: true, lost: true }); return false; }
    if (msg.op === 'play') {
      el.play().then(() => sendResponse({ ok: true }), (e) => sendResponse({ ok: false, error: String((e && e.message) || e) }));
      return true;
    }
    if (msg.op === 'pause') el.pause();
    else if (msg.op === 'seek') el.currentTime = msg.currentTime;
    else if (msg.op === 'props') {
      if ('volume' in msg) el.volume = msg.volume;
      if ('muted' in msg) el.muted = msg.muted;
      if ('playbackRate' in msg) el.playbackRate = msg.playbackRate;
    }
    sendResponse({ ok: true });
  } catch (e) {
    sendResponse({ ok: false, error: String((e && e.message) || e) });
  }
  return false;
});
