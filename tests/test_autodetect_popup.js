// The popup's per-site toggle: ask for that one origin, then tell the worker.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = require('./paths').extension;
const source = fs.readFileSync(path.join(root, 'autodetect.js'), 'utf8');
const popupHtml = fs.readFileSync(path.join(root, 'popup.html'), 'utf8');
const popupJs = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');
const i18nSrc = fs.readFileSync(path.join(root, 'i18n.js'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

const sandbox = { URL };
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'autodetect.js' });
const AutoDetect = sandbox.SaveZoneAutoDetect;

function api(overrides) {
  const calls = [];
  const chromeApi = {
    permissions: {
      request: async (permission) => {
        calls.push(['request', permission]);
        return true;
      },
    },
    runtime: {
      sendMessage: async (message) => {
        calls.push(['send', message]);
        return { ok: true, origins: ['https://example.com'] };
      },
    },
  };
  Object.assign(chromeApi.permissions, overrides);
  return { chromeApi, calls };
}

(async () => {
  // 1. Enabling asks for that one origin before it tells the worker.
  {
    const { chromeApi, calls } = api();
    const result = await AutoDetect.toggle('https://example.com', true, chromeApi);
    ok(result.ok === true, 'enabling succeeds');
    ok(JSON.stringify(calls[0]) === JSON.stringify(['request', { origins: ['https://example.com/*'] }]),
       'it requests the site, not all sites');
    const second = calls[1] || [null, {}];
    ok(second[0] === 'send'
       && second[1].type === 'ENABLE_AUTODETECT'
       && second[1].origin === 'https://example.com',
       'it enables the origin in the worker');
  }

  // 2. A refused permission means nothing is registered.
  {
    const { chromeApi, calls } = api({ request: async () => false });
    const result = await AutoDetect.toggle('https://example.com', true, chromeApi);
    ok(result.ok === false && result.reason === 'denied', 'a refusal is reported');
    ok(!calls.some((call) => call[0] === 'send'), 'no message is sent after a refusal');
  }

  // 3. Disabling needs no permission request.
  {
    const { chromeApi, calls } = api();
    const result = await AutoDetect.toggle('https://example.com', false, chromeApi);
    ok(result.ok === true, 'disabling succeeds');
    ok(!calls.some((call) => call[0] === 'request'), 'it asks for no permission');
    ok(calls[0][0] === 'send' && calls[0][1].type === 'DISABLE_AUTODETECT',
       'it disables the origin in the worker');
  }

  // 4. Only web origins are offered.
  {
    const { chromeApi, calls } = api();
    const result = await AutoDetect.toggle('chrome://extensions', true, chromeApi);
    ok(result.ok === false && result.reason === 'bad_origin', 'a non-http origin is refused');
    ok(calls.length === 0, 'nothing is requested or sent');
  }

  // 5. The popup has the control and the copy.
  ok(/id="autodetectToggle"/.test(popupHtml), 'the settings panel has the toggle');
  ok(/autodetect\.js/.test(popupHtml), 'the popup loads the toggle module');
  ok(/GET_AUTODETECT/.test(popupJs), 'the popup reads the enabled origins');
  ok(/ENABLE_AUTODETECT|SaveZoneAutoDetect\.toggle/.test(popupJs), 'the toggle is wired');

  const i18nSandbox = { window: {} };
  i18nSandbox.window = i18nSandbox;
  vm.createContext(i18nSandbox);
  vm.runInContext(i18nSrc, i18nSandbox, { filename: 'i18n.js' });
  const { STR, AR } = i18nSandbox.SZ_I18N;
  ['autodetect_site', 'autodetect_denied'].forEach((key) => {
    ok(!!STR[key] && !!AR[key] && STR[key] !== AR[key], `${key} is translated`);
  });

  if (process.exitCode) console.log('FAILED');
  else console.log(`ok ${pass} checks`);
})();
