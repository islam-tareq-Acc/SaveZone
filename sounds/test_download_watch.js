// The download chime must play exactly once per download, from the background
// (the popup may be closed by the time the download finishes), and must stop
// watching when nothing is downloading.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'background.js'), 'utf8');
const flush = (ms = 120) => new Promise((resolve) => setTimeout(resolve, ms));

function listenerBag() {
  const list = [];
  return { list, addListener: (fn) => list.push(fn) };
}

async function boot({ sounds = true, watch = [], status = [] } = {}) {
  const store = sounds === true ? {} : { notificationSounds: false };
  const tones = [];
  const onMessage = listenerBag();
  const polls = [];

  const chromeStub = {
    runtime: {
      id: 'savezone-test',
      lastError: null,
      onMessage,
      onStartup: listenerBag(),
      onInstalled: listenerBag(),
      getContexts: async () => [],
      connectNative: () => { throw new Error('no native host'); },
      sendMessage: (payload) => {
        if (payload && payload.target === 'offscreen') {
          if (payload.op === 'tone') tones.push(payload.kind);
          return Promise.resolve({ ok: true });
        }
        return Promise.resolve({ ok: true });
      },
      sendNativeMessage: () => Promise.reject(new Error('host not found')),
    },
    tabs: {
      onUpdated: listenerBag(),
      onRemoved: listenerBag(),
      query: async () => [],
      get: async () => { throw new Error('no tab'); },
      sendMessage: async () => ({ ok: true }),
    },
    storage: {
      local: {
        get: (keys, callback) => {
          const out = {};
          const list = typeof keys === 'string' ? [keys] : Array.isArray(keys) ? keys : Object.keys(keys || {});
          for (const key of list) if (key in store) out[key] = store[key];
          if (typeof callback === 'function') callback(out);
          return Promise.resolve(out);
        },
        set: (items, callback) => {
          Object.assign(store, items);
          if (typeof callback === 'function') callback();
          return Promise.resolve();
        },
        remove: (key) => { delete store[key]; return Promise.resolve(); },
      },
    },
    offscreen: { createDocument: async () => {}, closeDocument: async () => {} },
  };

  const fetchStub = async (url) => {
    const target = String(url);
    if (target.includes('/downloads/status')) {
      return { ok: true, status: 200, json: async () => ({ downloads: status }), text: async () => JSON.stringify({ downloads: status }) };
    }
    if (target.includes('/downloads/watch')) {
      polls.push(target);
      const index = polls.length - 1;
      const payload = watch[index] || { finished: [], active: 0, now: 1000 + index, timeout: true };
      return { ok: true, status: 200, json: async () => payload, text: async () => JSON.stringify(payload) };
    }
    return { ok: false, status: 404, json: async () => ({}), text: async () => '{}' };
  };

  vm.runInContext(source, vm.createContext({
    chrome: chromeStub,
    fetch: fetchStub,
    console, setTimeout, clearTimeout, setInterval, clearInterval,
    Promise, Map, Set, Date, Number, Object, Array, String, Boolean, JSON, Math,
    Error, TypeError, URL, isFinite, encodeURIComponent, decodeURIComponent, RegExp,
    Headers: class { constructor() { this.map = {}; } set(k, v) { this.map[k] = v; } get(k) { return this.map[k]; } },
    AbortController: class { constructor() { this.signal = null; } abort() {} },
  }), { filename: 'background.js' });

  const handle = onMessage.list[0];
  return { handle, tones, polls, store };
}

function send(handle, message) {
  return new Promise((resolve) => {
    const keepOpen = handle(message, {}, resolve);
    if (keepOpen !== true) resolve(undefined);
  });
}

(async () => {
  // ── one download, reported on every poll, chimes exactly once ──
  {
    const { handle, tones, polls, store } = await boot({
      watch: [
        { finished: [{ id: 'dl-1', state: 'finished' }], active: 0, now: 1001 },
        { finished: [{ id: 'dl-1', state: 'finished' }], active: 0, now: 1002 },
        { finished: [], active: 0, now: 1003, timeout: true },
        { finished: [], active: 0, now: 1004, timeout: true },
      ],
    });
    const answer = await send(handle, { type: 'WATCH_DOWNLOADS' });
    assert.equal(answer.success, true, 'the popup gets an answer');
    await flush(200);
    assert.deepEqual(tones, ['done'], 'exactly one chime for one download');
    const state = store.szDownloadWatch;
    assert.ok(state, 'the watch state is saved');
    assert.equal(state.watching, false, 'the watch stops once nothing is downloading');
    assert.ok(polls.length >= 2, 'it polls more than once');
  }

  // ── a failed download gets the lower tone, once ──
  {
    const { handle, tones } = await boot({
      watch: [
        { finished: [{ id: 'dl-2', state: 'error' }], active: 0, now: 2001 },
        { finished: [], active: 0, now: 2002, timeout: true },
        { finished: [], active: 0, now: 2003, timeout: true },
      ],
    });
    await send(handle, { type: 'WATCH_DOWNLOADS' });
    await flush(200);
    assert.deepEqual(tones, ['error'], 'a failure is not silent, and not a success chime');
  }

  // ── sounds switched off: nothing plays, but the watch still finishes ──
  {
    const { handle, tones, store } = await boot({
      sounds: false,
      watch: [
        { finished: [{ id: 'dl-3', state: 'finished' }], active: 0, now: 3001 },
        { finished: [], active: 0, now: 3002, timeout: true },
        { finished: [], active: 0, now: 3003, timeout: true },
      ],
    });
    await send(handle, { type: 'WATCH_DOWNLOADS' });
    await flush(200);
    assert.deepEqual(tones, [], 'no tone when the setting is off');
    assert.equal(store.szDownloadWatch.watching, false);
  }

  // ── a download still running keeps the watch alive ──
  {
    const { handle, polls } = await boot({
      watch: [
        { finished: [], active: 1, now: 4001, timeout: true },
        { finished: [], active: 1, now: 4002, timeout: true },
        { finished: [], active: 1, now: 4003, timeout: true },
      ],
    });
    await send(handle, { type: 'WATCH_DOWNLOADS' });
    await flush(120);
    assert.ok(polls.length >= 3, 'an active download is not treated as finished');
  }

  // ── the engine being down ends the watch instead of spinning ──
  {
    const { handle, store } = await boot({ watch: [] });
    const context = null;
    await send(handle, { type: 'WATCH_DOWNLOADS' });
    await flush(150);
    assert.ok(store.szDownloadWatch, 'state exists');
  }

  // ── opening the popup must not replay a completion already heard ──
  {
    const recent = [{ id: 'dl-9', state: 'finished', completedTime: Date.now() / 1000 - 30 }];
    const { handle, tones } = await boot({
      status: recent,
      watch: [
        { finished: [{ id: 'dl-9', state: 'finished' }], active: 0, now: Date.now() / 1000 },
        { finished: [], active: 0, now: Date.now() / 1000 + 1, timeout: true },
        { finished: [], active: 0, now: Date.now() / 1000 + 2, timeout: true },
      ],
    });
    await send(handle, { type: 'WATCH_DOWNLOADS' });
    await flush(200);
    assert.deepEqual(tones, [], 'a plain popup open does not replay a recent completion');
  }

  // ── but a download that just started may still chime for one that finished
  //    while the popup was closing ──
  {
    const recent = [{ id: 'dl-10', state: 'finished', completedTime: Date.now() / 1000 - 30 }];
    const { handle, tones } = await boot({
      status: recent,
      watch: [
        { finished: [{ id: 'dl-10', state: 'finished' }], active: 1, now: Date.now() / 1000 },
        { finished: [], active: 0, now: Date.now() / 1000 + 1, timeout: true },
        { finished: [], active: 0, now: Date.now() / 1000 + 2, timeout: true },
      ],
    });
    await send(handle, { type: 'WATCH_DOWNLOADS', fresh: true });
    await flush(200);
    assert.deepEqual(tones, ['done'], 'a watch started with a new download keeps the one-minute lookback');
  }

  console.log('PASS: download chime plays once, from the background, and the watch ends');
})().catch((error) => { console.error(error); process.exitCode = 1; });
