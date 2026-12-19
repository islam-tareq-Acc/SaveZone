// Runtime failures in the background worker: a tab that closes mid-command, a
// tab that no longer has a content script, an engine that is down or answering
// 500, a native host that refuses to connect, and a message type nobody handles.
// The real background.js runs in a vm sandbox; every scenario must answer
// cleanly and leave no unhandled promise behind.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = require('./paths').extension;
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');
const flush = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));

const rejections = [];
process.on('unhandledRejection', (error) => rejections.push(error));

function listenerBag() {
  const list = [];
  return { list, addListener: (fn) => list.push(fn) };
}

const onMessage = listenerBag();
const onUpdated = listenerBag();
const onRemoved = listenerBag();
const onStartup = listenerBag();
const onInstalled = listenerBag();

let fetchImpl = async () => { throw new TypeError('Failed to fetch'); };
const sentToTabs = [];
let tabSendFails = true;

const chromeStub = {
  runtime: {
    id: 'savezone-test',
    lastError: null,
    onMessage,
    onStartup,
    onInstalled,
    getContexts: async () => [],
    connectNative: () => { throw new Error('Specified native messaging host not found.'); },
    sendMessage: (payload) => {
      if (payload && payload.target === 'offscreen') return Promise.reject(new Error('no offscreen document'));
      return Promise.resolve({ ok: true });
    },
    sendNativeMessage: () => Promise.reject(new Error('host not found')),
  },
  tabs: {
    onUpdated,
    onRemoved,
    query: async () => [],
    get: async (tabId) => { throw new Error(`No tab with id: ${tabId}.`); },
    sendMessage: async (tabId, message) => {
      if (tabSendFails) throw new Error('Could not establish connection. Receiving end does not exist.');
      sentToTabs.push({ tabId, message });
      return { ok: true };
    },
  },
  storage: {
    local: {
      get: (keys, callback) => {
        const value = {};
        if (typeof keys === 'function') keys({});
        else if (typeof callback === 'function') callback(value);
        return Promise.resolve(value);
      },
      set: () => Promise.resolve(),
      remove: () => Promise.resolve(),
    },
    session: {
      get: (keys, callback) => {
        if (typeof callback === 'function') callback({});
        return Promise.resolve({});
      },
      set: () => Promise.resolve(),
    },
  },
  offscreen: { createDocument: async () => {}, closeDocument: async () => {} },
};

vm.runInContext(read('background.js'), vm.createContext({
  chrome: chromeStub,
  fetch: (...args) => fetchImpl(...args),
  console, setTimeout, clearTimeout, setInterval, clearInterval,
  Promise, Map, Set, Date, Number, Object, Array, String, Boolean, JSON, Math,
  Error, TypeError, URL, isFinite, encodeURIComponent, decodeURIComponent, RegExp,
  Headers: typeof Headers === 'function' ? Headers : class { constructor() {} set() {} get() {} },
  AbortController: typeof AbortController === 'function' ? AbortController : class { constructor() { this.signal = null; } abort() {} },
}), { filename: 'background.js' });

const handle = onMessage.list[0];
function send(message, sender = {}) {
  return new Promise((resolve) => {
    const keepOpen = handle(message, sender, resolve);
    if (keepOpen !== true) resolve(undefined);
  });
}

(async () => {
  // ── one listener per event, even if the worker is torn down and re-run ──
  assert.equal(onMessage.list.length, 1, 'message listener registered once');
  assert.equal(onUpdated.list.length, 1, 'tab update listener registered once');
  assert.equal(onRemoved.list.length, 1, 'tab removal listener registered once');

  // ── a tracked tab whose content script is gone ──
  const registered = await send({ type: 'REGISTER_AUDIO_TAB', videoId: 'BNymYygdPZM' }, { tab: { id: 7 } });
  assert.equal(registered.success, true, 'the tab is tracked');

  const command = await send({ type: 'PLAYER_COMMAND', payload: { type: 'VOLUME', volume: 40 } });
  assert.equal(command.success, true, 'a command with nowhere to go still answers');
  assert.equal(command.sent, 0, 'nothing was delivered');

  // ── tab closes while the worker holds state ──
  onRemoved.list[0](7);
  onRemoved.list[0](4242); // a tab the worker never tracked
  onUpdated.list[0](7, { status: 'loading' });
  onUpdated.list[0](4242, { status: 'loading', url: 'https://www.youtube.com/watch?v=BNymYygdPZM' });
  await flush(60);
  assert.deepEqual(rejections, [], 'no unhandled rejection from tab churn');

  // ── a reset from a popup (no sender tab) ──
  const reset = await send({ type: 'RESET_TAB_AUDIO', reason: 'test' }, {});
  assert.equal(reset.success, false, 'a reset with no tab answers false instead of throwing');

  // ── engine down ──
  fetchImpl = async () => { throw new TypeError('Failed to fetch'); };
  const offline = await send({ type: 'ENGINE_FETCH', path: '/formats/BNymYygdPZM' }, { tab: { id: 7 } });
  assert.equal(offline.ok, false, 'engine down is not a success');
  assert.equal(offline.status, 0, 'status 0 marks an unreachable engine');
  assert.equal(offline.engineOffline, true, 'the page is told the engine is offline');
  assert.ok(offline.error, 'the reason is passed on');

  // ── engine answers 500 ──
  fetchImpl = async () => ({
    ok: false, status: 500,
    headers: { get: () => 'application/json' },
    text: async () => '{"detail":"boom"}',
  });
  const failed = await send({ type: 'ENGINE_FETCH', path: '/formats/BNymYygdPZM' }, { tab: { id: 7 } });
  assert.equal(failed.ok, false);
  assert.equal(failed.status, 500, 'the real status reaches the page');
  assert.equal(failed.body, '{"detail":"boom"}', 'the body reaches the page');

  // ── native host refuses to connect ──
  const ensured = await send({ type: 'ENSURE_ENGINE' });
  assert.equal(ensured.ok, false, 'no engine was started');
  assert.ok(ensured.reason, 'and the reason is reported');

  // ── a message type nobody handles must not hang the sender ──
  const unknown = await send({ type: 'NOT_A_REAL_MESSAGE' });
  assert.equal(unknown, undefined, 'unhandled types answer immediately (false, not true)');

  await flush(60);
  assert.deepEqual(rejections, [], 'no unhandled rejection anywhere in the run');
  console.log('PASS: background survives dead tabs, a dead engine and a missing native host');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
