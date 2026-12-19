// DOWNLOAD_LINK: the popup's any-link message must reach /link/start on the
// engine with url, format_id and filename intact.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const source = fs.readFileSync(path.join(__dirname, '..', 'src', 'extension', 'background.js'), 'utf8');

const listeners = [];
const calls = [];
const nop = { addListener: () => {} };
const chromeStub = {
  runtime: {
    onMessage: { addListener: (fn) => listeners.push(fn) },
    onStartup: nop, onInstalled: nop,
    sendMessage: () => Promise.resolve({}),
  },
  tabs: { onUpdated: nop, onRemoved: nop, query: () => Promise.resolve([]), sendMessage: () => Promise.resolve() },
  storage: { local: { get: () => Promise.resolve({}), set: () => Promise.resolve(), remove: () => Promise.resolve() } },
  scripting: { executeScript: () => Promise.resolve() },
  offscreen: undefined,
  downloads: {},
};

const context = vm.createContext({
  chrome: chromeStub, console, setTimeout, clearTimeout, URL, URLSearchParams,
  fetch: (url, options) => { calls.push({ url, options }); return Promise.resolve({ ok: true, status: 200, headers: new Map(), json: () => Promise.resolve({ download_id: 'd1', status: 'downloading' }) }); },
  Promise, Error, TypeError, RegExp, JSON, Object, Array, Map, Set, Number, String, Boolean, Date, Math, Intl, TextEncoder, TextDecoder, AbortController, queueMicrotask, Headers, Request, Response,
});
vm.runInContext(source, context);
assert.equal(listeners.length, 1, 'exactly one runtime.onMessage listener');

const handler = listeners[0];
const result = new Promise((resolve) => {
  const keepAlive = handler({ type: 'DOWNLOAD_LINK', url: 'https://clips.example.com/watch/abc', formatId: 'main', filename: 'clip.wav' }, {}, resolve);
  assert.equal(keepAlive, true, 'async response expected');
});
result.then((response) => {
  assert.equal(response.success, true);
  assert.equal(calls.length, 1);
  assert.ok(calls[0].url.startsWith('http://127.0.0.1:18743/link/start?'), calls[0].url);
  const qs = new URL(calls[0].url).searchParams;
  assert.equal(qs.get('url'), 'https://clips.example.com/watch/abc');
  assert.equal(qs.get('format_id'), 'main');
  assert.equal(qs.get('filename'), 'clip.wav');
  console.log('PASS: DOWNLOAD_LINK routes to /link/start with url, format_id, filename');
}).catch((e) => { console.error(e); process.exitCode = 1; });
