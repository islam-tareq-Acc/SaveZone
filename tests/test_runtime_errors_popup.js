// Runtime failures in the popup: an engine that is down, one that hangs, 401 /
// 403 / 404 / 500 answers, a body that is not JSON, a storage write that
// rejects, and a tab that closes mid-command. The real popup.js runs against a
// stub DOM and a stub chrome; nothing may escape as an unhandled rejection and
// the popup must still initialise when markup is missing.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = require('./paths').extension;
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');
const flush = (ms = 30) => new Promise((resolve) => setTimeout(resolve, ms));

const rejections = [];
process.on('unhandledRejection', (error) => rejections.push(error));

function fakeEl(tag = 'div') {
  const el = {
    tagName: String(tag).toUpperCase(), style: {}, dataset: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    children: [], value: '', textContent: '', innerHTML: '', checked: false, disabled: false,
    offsetWidth: 0, offsetHeight: 0, scrollTop: 0, scrollHeight: 0, selectedIndex: 0,
    _listeners: {},
    addEventListener(type, fn) { (el._listeners[type] = el._listeners[type] || []).push(fn); },
    removeEventListener() {},
    click() { (el._listeners.click || []).forEach((fn) => fn({ preventDefault() {} })); },
    dispatchEvent() {},
    appendChild(child) { el.children.push(child); return child; },
    removeChild() {}, remove() {}, insertBefore() {}, replaceChildren() {},
    setAttribute() {}, removeAttribute() {}, getAttribute() { return null; }, hasAttribute() { return false; },
    querySelector() { return fakeEl(); }, querySelectorAll() { return []; },
    closest() { return null; }, contains() { return false; },
    focus() {}, blur() {}, scrollIntoView() {}, setSelectionRange() {},
    getBoundingClientRect() { return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }; },
    cloneNode() { return fakeEl(tag); }, animate() { return { finished: Promise.resolve(), cancel() {} }; },
    insertAdjacentHTML() {}, getContext() { return null; }, matches() { return false; },
    parentElement: null, firstElementChild: null, lastElementChild: null, nextSibling: null,
  };
  el.parentElement = null;
  return el;
}

const elementCache = new Map();
const documentListeners = {};
const documentStub = {
  readyState: 'complete',
  body: fakeEl('body'),
  head: fakeEl('head'),
  documentElement: fakeEl('html'),
  title: '',
  getElementById(id) {
    if (!elementCache.has(id)) elementCache.set(id, fakeEl('div'));
    return elementCache.get(id);
  },
  querySelector() { return fakeEl(); },
  querySelectorAll() { return []; },
  createElement(tag) { return fakeEl(tag); },
  createTextNode() { return {}; },
  addEventListener(type, fn) { (documentListeners[type] = documentListeners[type] || []).push(fn); },
  removeEventListener() {},
  execCommand() { return true; },
};

let fetchImpl = async () => ({ ok: true, status: 200, headers: { get: () => 'application/json' }, text: async () => '{}', json: async () => ({}) });
const storageCalls = [];
let storageImpl = () => Promise.resolve();

const chromeStub = {
  runtime: {
    id: 'savezone-test',
    lastError: null,
    onMessage: { addListener() {}, removeListener() {} },
    onInstalled: { addListener() {} },
    onStartup: { addListener() {} },
    sendMessage: (message, callback) => {
      if (typeof callback === 'function') { setTimeout(() => callback({ ok: true }), 0); return undefined; }
      return Promise.resolve({ ok: true });
    },
    getURL: (p) => `chrome-extension://test/${p}`,
  },
  storage: {
    onChanged: { addListener() {}, removeListener() {} },
    local: {
      get: (keys, callback) => {
        const value = {};
        if (typeof keys === 'function') keys(value);
        else if (typeof callback === 'function') callback(value);
        return Promise.resolve(value);
      },
      set: (items, callback) => { storageCalls.push(items); const pending = storageImpl(items); if (typeof callback === 'function') setTimeout(callback, 0); return pending; },
      remove: (keys, callback) => { if (typeof callback === 'function') setTimeout(callback, 0); return Promise.resolve(); },
    },
  },
  tabs: {
    query: async () => [{ id: 5, url: 'https://www.youtube.com/watch?v=BNymYygdPZM', active: true }],
    sendMessage: async () => { throw new Error('Could not establish connection. Receiving end does not exist.'); },
    get: async (id) => { throw new Error(`No tab with id: ${id}.`); },
    create: async () => ({}),
    update: async () => ({}),
  },
  i18n: { getMessage: (key) => key },
  downloads: { download: async () => 1 },
};

// i18n.js is loaded before popup.js in the real popup; here only the part the
// toggle depends on, so window.SZ_LANG tracks the chosen language.
const windowStub = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), open() {}, _dlFullData: null };

const context = vm.createContext({
  chrome: chromeStub,
  document: documentStub,
  window: windowStub,
  navigator: { clipboard: { writeText: async () => {} }, language: 'ar' },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  location: { href: 'chrome-extension://test/popup.html' },
  fetch: (...args) => fetchImpl(...args),
  szT: (key) => String(key),
  szSetLang: () => {},
  szApplyLang: (lang) => { windowStub.SZ_LANG = lang; },
  console, setTimeout, clearTimeout, setInterval, clearInterval,
  Promise, Map, Set, Date, Number, Object, Array, String, Boolean, JSON, Math, Intl,
  Error, TypeError, RangeError, URL, URLSearchParams, RegExp, isNaN, isFinite, parseInt, parseFloat,
  encodeURIComponent, decodeURIComponent, requestAnimationFrame: (fn) => setTimeout(fn, 0),
  Headers: typeof Headers === 'function' ? Headers : class { constructor() {} set() {} get() {} },
  AbortController: typeof AbortController === 'function' ? AbortController : class { constructor() { this.signal = null; } abort() {} },
});

vm.runInContext(read('popup.js'), context, { filename: 'popup.js' });

function jsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    text: async () => body,
    json: async () => JSON.parse(body),
  };
}

(async () => {
  // ── the popup still initialises when the markup it expects is missing ──
  for (const fn of documentListeners.DOMContentLoaded || []) fn();
  await flush(60);
  assert.deepEqual(rejections, [], 'popup initialisation left no unhandled rejection');

  // ── markup that no longer matches the script must not open a blank popup ──
  const realAddListener = chromeStub.runtime.onMessage.addListener;
  chromeStub.runtime.onMessage.addListener = () => { throw new Error('markup drift'); };
  let initThrew = false;
  try {
    for (const fn of documentListeners.DOMContentLoaded || []) fn();
  } catch (error) {
    initThrew = true;
  }
  chromeStub.runtime.onMessage.addListener = realAddListener;
  await flush(30);
  assert.equal(initThrew, false, 'a broken initialisation is reported, not thrown');
  assert.deepEqual(rejections, [], 'and it leaves no unhandled rejection');

  // ── the language marker names the language a tap switches to ──
  // The button is plain markup plus one mapping; the mapping is checked here,
  // and both states are rendered for real in the build check.
  const langLabelEl = context.document.getElementById('langToggleLabel');
  assert.equal(langLabelEl.textContent, 'AR', 'an English popup offers AR before any click');
  const popupSource = read('popup.js');
  assert.match(popupSource, /const marker = l === 'ar' \? 'EN' : 'AR';/, 'Arabic UI offers EN, English UI offers AR');
  assert.ok(popupSource.includes("'Switch to Arabic (AR)'"), 'the English accessible name says AR');
  assert.ok(popupSource.includes('التبديل إلى الإنجليزية (EN)'), 'the Arabic accessible name says EN');
  assert.ok(!popupSource.includes("? 'EN' : '\u0639'"), 'the old Arabic letter is gone');

  // ── engine unreachable ──
  fetchImpl = async () => { throw new TypeError('Failed to fetch'); };
  await assert.rejects(context.apiFetch('/ping'), /Failed to fetch/);

  // ── engine hangs: a request must not stay pending forever ──
  fetchImpl = (url, init) => new Promise((resolve, reject) => {
    if (init && init.signal && init.signal.addEventListener) {
      init.signal.addEventListener('abort', () => {
        const error = new Error('The operation was aborted.');
        error.name = 'AbortError';
        reject(error);
      });
    }
  });
  await assert.rejects(context.apiFetch('/formats/BNymYygdPZM', { timeoutMs: 30 }), (error) => {
    assert.equal(error.name, 'EngineOfflineError', 'a hang with no engine behind it is "not running", not a timeout');
    assert.equal(error.code, 'ENGINE_OFFLINE');
    assert.ok(!/\/formats/.test(error.message), 'the request path is not in the words he reads');
    assert.equal(error.debugPath, '/formats/BNymYygdPZM', 'the path is kept for the log, not for the panel');
    return true;
  });

  // ── engine alive but the site is slow: different words, same no-path rule ──
  fetchImpl = (url, init) => {
    if (String(url).endsWith('/ping')) {
      return Promise.resolve(jsonResponse(200, JSON.stringify({ status: 'ok', engine: 'savezone' })));
    }
    return new Promise((resolve, reject) => {
      if (init && init.signal && init.signal.addEventListener) {
        init.signal.addEventListener('abort', () => {
          const error = new Error('The operation was aborted.');
          error.name = 'AbortError';
          reject(error);
        });
      }
    });
  };
  await assert.rejects(context.apiFetch('/formats/BNymYygdPZM', { timeoutMs: 30 }), (error) => {
    assert.equal(error.name, 'EngineSlowError', 'a live engine that is slow says so');
    assert.ok(!/\/formats/.test(error.message), 'and still does not print the path');
    return true;
  });

  // ── every error status reaches the caller as an Error, not undefined ──
  for (const status of [401, 403, 404, 500]) {
    fetchImpl = async () => jsonResponse(status, `{"detail":"engine says ${status}"}`);
    await assert.rejects(context.apiJson('/formats/BNymYygdPZM'), (error) => {
      assert.equal(error.status, status);
      assert.match(error.message, new RegExp(String(status)));
      return true;
    });
  }

  // ── a body that is not JSON ──
  fetchImpl = async () => jsonResponse(200, '<html>proxy error</html>');
  await assert.rejects(context.apiJson('/formats/BNymYygdPZM'), /could not read/);

  // ── a good answer still parses ──
  fetchImpl = async () => jsonResponse(200, '{"title":"ok"}');
  assert.deepEqual(await context.apiJson('/formats/BNymYygdPZM'), { title: 'ok' });

  // ── storage quota: warn once, never throw, never recurse ──
  storageCalls.length = 0;
  storageImpl = () => Promise.reject(new Error('QUOTA_BYTES quota exceeded'));
  context.savePrefs({ userVolume: 50 });
  context.savePrefs({ userVolume: 60 });
  await flush(40);
  assert.equal(storageCalls.length, 2, 'one storage write per savePrefs call');
  assert.deepEqual(rejections, [], 'a rejected storage write is caught');

  // ── storage that throws synchronously ──
  storageImpl = () => { throw new Error('Extension context invalidated.'); };
  assert.doesNotThrow(() => context.savePrefs({ userVolume: 70 }));
  await flush(20);

  // ── a tab that closed while the command was in flight ──
  storageImpl = () => Promise.resolve();
  await assert.doesNotReject(context.sendToActiveTab({ type: 'VOLUME', volume: 10 }));
  await assert.doesNotReject(context.sendToPlayer({ type: 'VOLUME', volume: 10 }));

  await flush(60);
  assert.deepEqual(rejections, [], 'no unhandled rejection anywhere in the run');
  console.log('PASS: popup survives a dead engine, bad answers and storage failures');
  process.exit(0);
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
