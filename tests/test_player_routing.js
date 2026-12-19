// PLAYER_COMMAND: the popup is often opened on a site other than YouTube, where
// there is no content script to talk to. Volume, speed and the transport buttons
// must still reach the tab that is playing, so the popup hands them to the
// background, which knows the tracked player tab.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = require('./paths').extension;
const source = fs.readFileSync(path.join(root, 'background.js'), 'utf8');
const popupSource = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');

function makeState(opts) {
  const youtube = (opts.youtubeTabs || []).map((id) => ({ id, url: 'https://www.youtube.com/watch?v=v' + id }));
  let active = null;
  if (opts.activeTabId != null) {
    active = opts.activeTabIsYoutube
      ? { id: opts.activeTabId, url: 'https://www.youtube.com/watch?v=active' }
      : { id: opts.activeTabId, url: 'https://edraak.org/course/1' };
  }
  return {
    query: (q) => {
      if (!q || Object.keys(q).length === 0) return Promise.resolve(youtube.concat(active ? [active] : []));
      if (q.url) return Promise.resolve(youtube);
      if (q.active) return Promise.resolve(active ? [active] : []);
      return Promise.resolve([]);
    },
  };
}

function loadBackground(state) {
  const listeners = [];
  const sent = [];
  const nop = { addListener: () => {} };
  const chromeStub = {
    runtime: {
      onMessage: { addListener: (fn) => listeners.push(fn) },
      onStartup: nop, onInstalled: nop,
      sendMessage: () => Promise.resolve({}),
      getContexts: () => Promise.resolve([]),
    },
    tabs: {
      onUpdated: nop, onRemoved: nop,
      query: (q) => state.query(q),
      sendMessage: (tabId, payload) => { sent.push({ tabId, payload }); return Promise.resolve(); },
    },
    storage: { local: { get: () => Promise.resolve({}), set: () => Promise.resolve(), remove: () => Promise.resolve() } },
    scripting: { executeScript: () => Promise.resolve() },
    action: { openPopup: () => Promise.resolve() },
    downloads: {},
  };
  const context = vm.createContext({
    chrome: chromeStub, console, setTimeout, clearTimeout, URL, URLSearchParams,
    fetch: () => Promise.resolve({ ok: true, status: 200, headers: new Map(), json: () => Promise.resolve({}) }),
    Promise, Error, TypeError, RegExp, JSON, Object, Array, Map, Set, Number, String, Boolean, Date, Math, Intl,
    TextEncoder, TextDecoder, AbortController, queueMicrotask, Headers, Request, Response,
  });
  vm.runInContext(source, context);
  assert.equal(listeners.length, 1, 'exactly one runtime.onMessage listener');
  return { handler: listeners[0], sent };
}

function ask(handler, message, sender) {
  return new Promise((resolve) => {
    const keepAlive = handler(message, sender || {}, resolve);
    assert.equal(keepAlive, true, 'async response expected for ' + message.type);
  });
}

async function register(handler, tabId, videoId) {
  await ask(handler, { type: 'REGISTER_AUDIO_TAB', videoId: videoId || 'vid', title: 't' }, { tab: { id: tabId } });
}

const transports = [
  { type: 'VOLUME', volume: 0.4 },
  { type: 'SET_SPEED', speed: 1.5 },
  { type: 'PAUSE' },
  { type: 'PLAY' },
  { type: 'SKIP', delta: 10 },
  { type: 'SEEK', position: 0.5 },
  { type: 'TOGGLE_PLAYER' },
];

(async () => {
  // A. One tracked player tab, popup opened on a non-YouTube site.
  for (const message of transports) {
    const { handler, sent } = loadBackground(makeState({ youtubeTabs: [42], activeTabId: 7 }));
    await register(handler, 42);
    const response = await ask(handler, { type: 'PLAYER_COMMAND', payload: message });
    assert.equal(response.success, true, message.type + ': success');
    assert.ok(response.sent >= 1, message.type + ': reported a delivery');
    assert.deepEqual(sent.map((s) => s.tabId), [42], message.type + ': delivered to the playing tab only');
    assert.deepEqual(sent[0].payload, message, message.type + ': payload passed through unchanged');
  }

  // B. Volume and speed are preferences: every tracked tab follows, and the
  //    tab the popup is open on (no content script) is never targeted.
  for (const message of [{ type: 'VOLUME', volume: 0.2 }, { type: 'SET_SPEED', speed: 2 }]) {
    const { handler, sent } = loadBackground(makeState({ youtubeTabs: [42, 43], activeTabId: 7 }));
    await register(handler, 42);
    await register(handler, 43);
    await ask(handler, { type: 'PLAYER_COMMAND', payload: message });
    assert.deepEqual(sent.map((s) => s.tabId).sort(), [42, 43], message.type + ': all tracked tabs');
  }

  // C. Nothing tracked yet: the active YouTube tab is the player.
  {
    const { handler, sent } = loadBackground(makeState({ youtubeTabs: [], activeTabId: 5, activeTabIsYoutube: true }));
    const response = await ask(handler, { type: 'PLAYER_COMMAND', payload: { type: 'PLAY' } });
    assert.equal(response.sent, 1, 'fallback to the active YouTube tab');
    assert.deepEqual(sent.map((s) => s.tabId), [5]);
  }

  // D. Nothing tracked and the popup is on another site: any YouTube tab wins
  //    over dropping the command.
  {
    const { handler, sent } = loadBackground(makeState({ youtubeTabs: [9], activeTabId: 7 }));
    const response = await ask(handler, { type: 'PLAYER_COMMAND', payload: { type: 'PAUSE' } });
    assert.equal(response.sent, 1, 'fallback to an open YouTube tab');
    assert.deepEqual(sent.map((s) => s.tabId), [9]);
  }

  // E. Junk payloads are ignored instead of broadcast.
  {
    const { handler, sent } = loadBackground(makeState({ youtubeTabs: [42], activeTabId: 7 }));
    await register(handler, 42);
    const response = await ask(handler, { type: 'PLAYER_COMMAND' });
    assert.equal(response.sent, 0, 'no payload: nothing sent');
    assert.deepEqual(sent, [], 'no payload: no tab messaged');
  }

  // F. The popup must route transport commands through sendToPlayer.
  assert.ok(popupSource.includes('async function sendToPlayer('), 'sendToPlayer exists');
  assert.ok(popupSource.includes("chrome.runtime.sendMessage({ type: 'PLAYER_COMMAND', payload: msg })"),
    'sendToPlayer hands the command to the background');
  for (const needle of [
    "sendToPlayer({ type: 'SET_SPEED'",
    "sendToPlayer({ type: 'VOLUME'",
    "sendToPlayer({ type: 'SKIP'",
    "sendToPlayer({ type: 'SEEK'",
    "sendToPlayer({ type: 'TOGGLE_PLAYER'",
    "sendToPlayer({ type: isPlaying ? 'PAUSE' : 'PLAY' })",
  ]) {
    assert.ok(popupSource.includes(needle), 'popup routes through sendToPlayer: ' + needle);
  }
  assert.ok(!/chrome\.tabs\.sendMessage\(tab\.id, \{ type: 'SKIP'/.test(popupSource),
    'popup no longer sends SKIP straight to the active tab');
  assert.ok(!/chrome\.tabs\.sendMessage\(tab\.id, \{\s*type: isPlaying \? 'PAUSE' : 'PLAY'/.test(popupSource),
    'popup no longer sends play/pause straight to the active tab');

  console.log('PASS: player commands reach the playing tab from any active site');
})().catch((e) => { console.error(e); process.exitCode = 1; });
