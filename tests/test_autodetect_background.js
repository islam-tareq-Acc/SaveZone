// The page detector is registered per origin the user enabled, survives a
// service-worker restart, and never runs on a site by itself.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = require('./paths').extension;
const source = fs.readFileSync(path.join(root, 'background.js'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

const nop = () => {};
const registered = [];
const unregistered = [];
const messages = [];
const stored = {};
let onMessage = null;

const chromeStub = {
  runtime: {
    onMessage: { addListener: (fn) => { onMessage = fn; } },
    onStartup: { addListener: nop },
    onInstalled: { addListener: nop },
    sendMessage: () => Promise.resolve({}),
    getContexts: () => Promise.resolve([]),
    lastError: null,
  },
  tabs: {
    onUpdated: { addListener: nop },
    onRemoved: { addListener: nop },
    query: async () => [],
    sendMessage: async () => {},
  },
  storage: {
    local: {
      get: async (key) => {
        if (typeof key === 'string') return { [key]: stored[key] };
        return { ...stored };
      },
      set: async (values) => { Object.assign(stored, values); },
      remove: async () => {},
    },
  },
  scripting: {
    registerContentScripts: async (scripts) => { registered.push(...scripts); },
    unregisterContentScripts: async ({ ids }) => { unregistered.push(...ids); },
    getRegisteredContentScripts: async () => registered,
  },
  action: { openPopup: () => Promise.resolve() },
  offscreen: { createDocument: () => Promise.resolve() },
  downloads: {},
};

const sandbox = {
  chrome: chromeStub, console, Promise, setTimeout, clearTimeout, URL, URLSearchParams,
  fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) }),
  Error, TypeError, RegExp, JSON, Object, Array, Map, Set, Number, String, Boolean,
  Date, Math, Intl, TextEncoder, TextDecoder, AbortController, queueMicrotask,
  Headers, Request, Response,
};
vm.runInContext(source, vm.createContext(sandbox), { filename: 'background.js' });

function ask(message) {
  return new Promise((resolve) => {
    const kept = onMessage(message, {}, resolve);
    if (kept !== true) resolve(undefined);
  });
}

(async () => {
  ok(typeof onMessage === 'function', 'background.js has a message listener');

  // 1. Enabling one origin registers exactly one script for that site.
  const enabled = await ask({ type: 'ENABLE_AUTODETECT', origin: 'https://example.com' });
  ok(enabled && enabled.ok === true, 'enabling answers ok');
  ok(registered.length === 1, 'one script is registered');
  const script = registered[0] || { id: null, matches: [], js: [] };
  ok(script.id === 'savezone-detect:https://example.com', 'the id names the origin');
  ok(script.matches.length === 1 && script.matches[0] === 'https://example.com/*',
     'the match is the site, not all sites');
  ok(script.js.length === 1 && script.js[0] === 'detect.js', 'it loads detect.js');
  ok(JSON.stringify(stored.sz_autodetect_origins) === JSON.stringify(['https://example.com']),
     'the origin is stored');

  // 2. Asking again does not register a second script or duplicate the origin.
  await ask({ type: 'ENABLE_AUTODETECT', origin: 'https://example.com' });
  ok(registered.length === 1, 'a second enable registers nothing new');
  ok(stored.sz_autodetect_origins.length === 1, 'a second enable stores no duplicate');

  // 3. GET_AUTODETECT reports the list.
  const listed = await ask({ type: 'GET_AUTODETECT' });
  ok(listed && listed.origins.length === 1 && listed.origins[0] === 'https://example.com',
     'the popup can read the enabled origins');

  // 4. Disabling removes the script and the origin.
  const disabled = await ask({ type: 'DISABLE_AUTODETECT', origin: 'https://example.com' });
  ok(disabled && disabled.ok === true, 'disabling answers ok');
  ok(unregistered.includes('savezone-detect:https://example.com'), 'the script is unregistered');
  ok(stored.sz_autodetect_origins.length === 0, 'the origin is gone');

  // 5. A non-web origin is refused; the detector never runs on chrome:// pages.
  const bad = await ask({ type: 'ENABLE_AUTODETECT', origin: 'chrome://extensions' });
  ok(bad && bad.ok === false, 'a non-http origin is refused');
  ok(registered.length === 1, 'nothing is registered for it');

  // 6. A fresh service worker puts back the scripts it is missing.
  stored.sz_autodetect_origins = ['https://news.example'];
  registered.length = 0;
  const second = { ...sandbox };
  vm.runInContext(source, vm.createContext(second), { filename: 'background.js' });
  await new Promise((r) => setTimeout(r, 30));
  ok(registered.length === 1
     && (registered[0] || {}).id === 'savezone-detect:https://news.example',
     'a restarted worker restores the stored origin');

  if (process.exitCode) console.log('FAILED');
  else console.log(`ok ${pass} checks`);
})();
