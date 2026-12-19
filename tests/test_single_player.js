// One player per tab. The real background.js, offscreen.js and remote_audio.js
// are wired together in vm sandboxes with a fake Audio element, then the sequence
// the user reported is replayed: play, leave/reload, come back, start again.
// The observable result is how many audio elements are streaming at once.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = require('./paths').extension;
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');

const STREAM = 'http://127.0.0.1:18743/audio/BNymYygdPZM?format_id=18&t=tok&n=';
const nop = { addListener: () => {} };
const flush = (ms = 25) => new Promise((resolve) => setTimeout(resolve, ms));

// ── Fake <audio> living in the offscreen document ──
const audios = [];
class FakeAudio {
  constructor() {
    this.currentTime = 0;
    this.duration = 300;
    this.paused = true;
    this.readyState = 4;
    this.error = null;
    this.volume = 1;
    this.muted = false;
    this.playbackRate = 1;
    this.preload = 'none';
    this._src = '';
    this._listeners = {};
    audios.push(this);
  }
  get src() { return this._src; }
  set src(value) { this._src = String(value || ''); this.paused = true; }
  getAttribute(name) { return name === 'src' ? (this._src || null) : null; }
  removeAttribute(name) { if (name === 'src') this._src = ''; }
  load() {}
  play() { this.paused = false; return Promise.resolve(); }
  pause() { this.paused = true; }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  removeEventListener() {}
}

const playing = () => audios.filter((a) => a._src && !a.paused);
const playingUrls = () => playing().map((a) => a._src);

// ── the real offscreen document ──
const offListeners = [];
const offChrome = {
  runtime: {
    onMessage: { addListener: (fn) => offListeners.push(fn) },
    // RA_EVT back to the extension, exactly as offscreen.js sends it.
    sendMessage: (payload) => { if (bgHandler) bgHandler(payload, {}, () => {}); return Promise.resolve(); }
  }
};
vm.runInContext(read('offscreen.js'), vm.createContext({
  chrome: offChrome, Audio: FakeAudio, console, Promise, Map, Number, Object, Array, String,
  Boolean, JSON, isFinite, Error, TypeError
}));
const offHandler = offListeners[0];
assert.ok(offHandler, 'offscreen.js registered a message listener');

// ── the real background service worker ──
let bgHandler = null;
const updatedListeners = [];
const removedListeners = [];
const contentByTab = new Map();
const bgChrome = {
  runtime: {
    onMessage: { addListener: (fn) => { bgHandler = fn; } },
    sendMessage: (payload) => {
      if (payload && payload.target === 'offscreen') {
        return new Promise((resolve) => {
          let done = false;
          const respond = (res) => { if (!done) { done = true; resolve(res); } };
          const keep = offHandler(payload, { id: 'ext' }, respond);
          if (keep !== true && !done) respond(undefined);
        });
      }
      return Promise.resolve({});
    },
    getContexts: () => Promise.resolve([{ contextType: 'OFFSCREEN_DOCUMENT' }]),
    onStartup: nop, onInstalled: nop, lastError: null
  },
  tabs: {
    onUpdated: { addListener: (fn) => updatedListeners.push(fn) },
    onRemoved: { addListener: (fn) => removedListeners.push(fn) },
    query: () => Promise.resolve([]),
    sendMessage: (tabId, msg) => {
      const inst = contentByTab.get(tabId);
      if (inst) for (const fn of inst.listeners) fn(msg, {}, () => {});
      return Promise.resolve();
    }
  },
  storage: { local: { get: () => Promise.resolve({}), set: () => Promise.resolve(), remove: () => Promise.resolve() } },
  scripting: { executeScript: () => Promise.resolve() },
  action: { openPopup: () => Promise.resolve() },
  offscreen: { createDocument: () => Promise.resolve() },
  downloads: {}
};
vm.runInContext(read('background.js'), vm.createContext({
  chrome: bgChrome, console, Promise, setTimeout, clearTimeout, URL, URLSearchParams,
  fetch: () => Promise.resolve({ ok: true, status: 200, headers: new Map(), json: () => Promise.resolve({}) }),
  Error, TypeError, RegExp, JSON, Object, Array, Map, Set, Number, String, Boolean, Date, Math,
  Intl, TextEncoder, TextDecoder, AbortController, queueMicrotask, Headers, Request, Response
}));
assert.ok(bgHandler, 'background.js registered a message listener');
assert.equal(updatedListeners.length, 1);
assert.equal(removedListeners.length, 1);

// ── a content script instance (the real remote_audio.js) ──
function openTab(tabId) {
  const listeners = [];
  const chromeStub = {
    runtime: {
      onMessage: { addListener: (fn) => listeners.push(fn) },
      lastError: null,
      sendMessage: (payload, cb) => {
        let done = false;
        const respond = (res) => { if (!done) { done = true; if (cb) cb(res); } };
        const keep = bgHandler(payload, { tab: { id: tabId } }, respond);
        if (keep !== true && !done) respond(undefined);
        return undefined;
      }
    }
  };
  const context = vm.createContext({
    chrome: chromeStub, console, Promise, Map, Number, Object, Array, String, Boolean, JSON,
    isFinite, Date, Error
  });
  vm.runInContext(read('remote_audio.js'), context);
  const instance = {
    tabId,
    listeners,
    api: context.SaveZoneRemoteAudio,
    send: (msg) => chromeStub.runtime.sendMessage(msg, () => {})
  };
  // A reload replaces the document for that tab, exactly like the browser does.
  contentByTab.set(tabId, instance);
  return instance;
}

async function startPlayback(instance, url) {
  const audio = new instance.api.RemoteAudio();
  audio.src = url;
  await audio.play();
  await flush();
  return audio;
}

(async () => {
  // 1. Playing on YouTube, tab 5.
  const first = openTab(5);
  await startPlayback(first, STREAM + 'a');
  assert.equal(playing().length, 1, 'one stream while playing');
  assert.deepEqual(playingUrls(), [STREAM + 'a']);

  // 2. He leaves: the document goes away and says so on pagehide.
  first.send({ type: 'RESET_TAB_AUDIO', reason: 'pagehide' });
  await flush();
  assert.equal(playing().length, 0, 'pagehide stops the stream');
  assert.equal(audios[0]._src, '', 'the old element was torn down');

  // 3. He comes back and starts the same audio again: exactly one stream.
  const second = openTab(5);
  await startPlayback(second, STREAM + 'b');
  assert.equal(playing().length, 1, 'only the new player streams');
  assert.deepEqual(playingUrls(), [STREAM + 'b']);

  // 4. Worst case: the old document never said pagehide (crash, killed tab
  //    process). The new source still replaces the orphan.
  const third = openTab(5);
  await startPlayback(third, STREAM + 'c');
  assert.equal(playing().length, 1, 'a new source replaces the orphaned element');
  assert.deepEqual(playingUrls(), [STREAM + 'c']);

  // 5. A second tab is a second legitimate player.
  const otherTab = openTab(7);
  await startPlayback(otherTab, STREAM + 'd');
  assert.equal(playing().length, 2, 'two tabs can play at the same time');

  // 6. Reloading tab 5 must not touch tab 7.
  const fourth = openTab(5);
  await startPlayback(fourth, STREAM + 'e');
  assert.equal(playing().length, 2, 'still one player per tab');
  assert.deepEqual(playingUrls().sort(), [STREAM + 'd', STREAM + 'e'].sort());

  // 7. Closing tab 7 stops only tab 7.
  removedListeners[0](7, {});
  await flush();
  assert.deepEqual(playingUrls(), [STREAM + 'e'], 'closing a tab stops its own audio');

  // 8. A document load in a tab stops that tab's audio before the new page runs.
  updatedListeners[0](5, { status: 'loading' }, {});
  await flush();
  assert.equal(playing().length, 0, 'a page load tears the stream down');

  // 9. Everything is torn down: no element is left holding a source.
  assert.equal(audios.filter((a) => a._src).length, 0, 'no orphaned sources remain');

  console.log('PASS: only one audio stream plays per tab, across reloads and returns');
})().catch((e) => { console.error(e); process.exitCode = 1; });
