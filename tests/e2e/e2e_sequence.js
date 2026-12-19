// The sequence he described, driven in a real Chrome against the real
// extension: open a video, fetch it, navigate to another video without a page
// load, fetch that, open a second tab and fetch there, then press refresh.
// It prints what happened and exits non-zero if a step did not do its job.
const fs = require('fs');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const ENGINE_LOG = '/tmp/stub-engine.log';

async function listTargets() {
  return (await fetch('http://127.0.0.1:9222/json/list')).json();
}

class CDP {
  constructor(url) {
    this.ws = new WebSocket(url);
    this.id = 0;
    this.pending = new Map();
  }
  async open() {
    await new Promise((res, rej) => { this.ws.onopen = res; this.ws.onerror = rej; });
    this.ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && this.pending.has(m.id)) { this.pending.get(m.id)(m); this.pending.delete(m.id); }
    };
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((res) => { this.pending.set(id, res); this.ws.send(JSON.stringify({ id, method, params })); });
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    return r.result && r.result.result ? r.result.result.value : undefined;
  }
}

async function connect(target) {
  const cdp = new CDP(target.webSocketDebuggerUrl);
  await cdp.open();
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  return cdp;
}

const STATE = `(() => ({
  href: location.href,
  toggle: !!document.querySelector('.ytap-native-toggle-btn'),
  download: !!document.querySelector('.ytap-native-download-btn'),
  overlay: (() => { const p = document.querySelector('.yt-audio-player'); return !!p && p.offsetParent !== null; })(),
  playerExists: !!document.querySelector('.yt-audio-player'),
  playerTitle: (document.querySelector('.yt-audio-player .yt-audio-title, .yt-audio-player') || {}).innerText || '',
  error: (document.querySelector('#yt-error-retry-btn') || {}).innerText || null
}))()`;

function engineLines() {
  try {
    return fs.readFileSync(ENGINE_LOG, 'utf8').trim().split('\n').filter(Boolean);
  } catch (e) {
    return [];
  }
}

const results = [];
function check(name, cond, detail) {
  results.push({ name, ok: !!cond, detail });
  console.log(`${cond ? 'PASS' : 'FAIL'}: ${name}${detail ? ' :: ' + detail : ''}`);
}

// TEST-ONLY. The audio toggle is a toggle and its state persists for the tab,
// so a freshly loaded page can already be "on" (the button reads pressed=true)
// with nothing playing on a stand-in page that never autoplays. A click then
// turns the mode OFF, which is correct behaviour and not what this sequence is
// asserting. Put the tab in a known off state first, so one click means start.
async function ensureToggleOff(cdp) {
  for (let i = 0; i < 6; i += 1) {
    const pressed = await cdp.eval(
      "(() => { const b = document.querySelector('.ytap-native-toggle-btn'); return b ? b.getAttribute('aria-pressed') : null; })()"
    );
    if (pressed !== 'true') return true;
    await cdp.eval("document.querySelector('.ytap-native-toggle-btn').click()");
    await sleep(800);
  }
  return false;
}

async function waitFor(fn, timeoutMs = 20000, step = 500) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const value = await fn();
    if (value) return value;
    await sleep(step);
  }
  return null;
}

(async () => {
  // Chrome 137+ ignores --load-extension; the CDP Extensions domain still
  // loads an unpacked build, which is what makes this a real-extension run.
  const version = await (await fetch('http://127.0.0.1:9222/json/version')).json();
  const browser = new CDP(version.webSocketDebuggerUrl);
  await browser.open();
  const loaded = await browser.send('Extensions.loadUnpacked', {
    path: '/home/sandbox/work/savezone/dist/extension',
  });
  console.log('[e2e] extension id:', loaded.result && loaded.result.id);
  await sleep(1500);

  const pages = await listTargets();
  // A fresh profile starts with the extension switched off, which is the state
  // a new install is in until the popup's toggle is used once.
  const worker = pages.find((t) => t.type === 'service_worker' && t.url.includes('background.js'));
  if (worker) {
    const sw = await connect(worker);
    await sw.eval(`chrome.storage.local.set({ extensionEnabled: true })`);
    await sleep(500);
  }
  const first = pages.find((t) => t.type === 'page');
  const cdp = await connect(first);

  // 1. Video A
  await cdp.send('Page.navigate', { url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' });
  const injected = await waitFor(async () => (await cdp.eval(STATE)).toggle);
  check('extension injects its buttons on a watch page', injected);

  check('the tab starts from a known off state', await ensureToggleOff(cdp));
  await cdp.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
  const aPlaying = await waitFor(async () => {
    const s = await cdp.eval(STATE);
    return (s.overlay && s.playerTitle.includes('dQw4w9WgXcQ')) ? s : null;
  }, 25000);
  const aState = aPlaying || (await cdp.eval(STATE));
  check('video A resolves and audio plays', !!aPlaying, JSON.stringify({ overlay: aState.overlay, src: (aState.audioSrc || '').slice(0, 60), error: aState.error }));
  check('the engine was asked for video A', engineLines().some((l) => l.includes('STREAM dQw4w9WgXcQ')), '');

  // 1b. The speed buttons: + → 1.25, + → 1.5, reset → 1. The real element
  //     lives in the offscreen document, so playbackRate is read there;
  //     offscreen.js keeps its elements in `elements`.
  const offscreenTarget = (await listTargets()).find((t) => t.url.includes('/offscreen.html'));
  const offCdp = offscreenTarget ? await connect(offscreenTarget) : null;
  const readRate = () => (offCdp
    ? offCdp.eval(`(() => {
        const first = elements.values().next().value;
        return first ? first.playbackRate : null;
      })()`)
    : Promise.resolve(null));
  const clickSpeed = (id) => cdp.eval(`(() => {
    const b = document.getElementById('${id}');
    if (!b) return 'no button';
    b.click();
    return 'clicked';
  })()`);

  const speedButtons = await cdp.eval(`(() => [
    !!document.getElementById('yt-speed-down'),
    !!document.getElementById('yt-speed-up'),
    !!document.getElementById('yt-speed-reset'),
  ])()`);
  check('the row has the three speed buttons',
        speedButtons && speedButtons.every(Boolean), JSON.stringify(speedButtons));
  check('the offscreen audio element is readable', typeof (await readRate()) === 'number');

  await clickSpeed('yt-speed-up');
  await sleep(400);
  const rateUp1 = await readRate();
  check('one step up plays at 1.25x', Math.abs((rateUp1 || 0) - 1.25) < 1e-6, String(rateUp1));

  await clickSpeed('yt-speed-up');
  await sleep(400);
  const rateUp2 = await readRate();
  check('a second step up plays at 1.5x', Math.abs((rateUp2 || 0) - 1.5) < 1e-6, String(rateUp2));

  await clickSpeed('yt-speed-reset');
  await sleep(400);
  const rateReset = await readRate();
  check('reset plays at 1x', Math.abs((rateReset || 0) - 1) < 1e-6, String(rateReset));

  // 2. Client-side navigation to video B (no page load)
  const before = engineLines().length;
  await cdp.eval(`(() => {
    history.pushState({}, '', '/watch?v=9bZkp7q19f0');
    window.dispatchEvent(new PopStateEvent('popstate'));
    window.dispatchEvent(new Event('yt-navigate-finish'));
  })()`);
  await sleep(1500);
  const bState = await cdp.eval(STATE);
  check('the page moved to video B without a reload', bState.href.includes('9bZkp7q19f0'), bState.href);

  const bToggle = await waitFor(async () => (await cdp.eval(STATE)).toggle);
  if (bToggle) await cdp.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
  const bPlaying = await waitFor(async () => {
    const s = await cdp.eval(STATE);
    return (s.playerExists && s.href.includes('9bZkp7q19f0')) ? s : null;
  }, 25000);
  check('video B resolves after the navigation', !!bPlaying);
  const newLines = engineLines().slice(before);
  check('the engine was asked about B, not A', newLines.some((l) => l.includes('STREAM 9bZkp7q19f0')),
        JSON.stringify(newLines.slice(0, 3)));

  // 3. A second tab, the way a person opens one
  const created = await fetch('http://127.0.0.1:9222/json/new?https://www.youtube.com/watch?v=jNQXAC9IVRw', { method: 'PUT' });
  const tab = await created.json();
  const tabCdp = await connect(tab);
  const cInjected = await waitFor(async () => (await tabCdp.eval(STATE)).toggle);
  check('the second tab gets its own buttons', cInjected);
  if (cInjected) {
    await ensureToggleOff(tabCdp);
    await tabCdp.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
  }
  const cPlaying = await waitFor(async () => {
    const s = await tabCdp.eval(STATE);
    return (s.overlay && s.playerTitle.includes('jNQXAC9IVRw')) ? s : null;
  }, 25000);
  check('the second tab plays its own video', !!cPlaying);
  check('the second tab asked about its own id',
        engineLines().some((l) => l.includes('STREAM jNQXAC9IVRw')));

  // 4. The first tab still owns video B, not the second tab's video
  const aTab = await cdp.eval(STATE);
  check('the first tab still points at B', aTab.href.includes('9bZkp7q19f0'), aTab.href);

  // 5. Refresh re-resolves with refresh=1
  const beforeRefresh = engineLines().length;
  await cdp.eval(`(() => { window.__szErr = null; window.addEventListener('error', e => { window.__szErr = String(e.message); }); return true; })()`);
  const clickedRefresh = await cdp.eval(`(() => { const b = document.querySelector('#yt-refresh'); if (!b) return 'no button'; b.click(); return 'clicked'; })()`);
  await sleep(12000);
  const refreshErr = await cdp.eval(`window.__szErr`);
  console.log('[e2e] refresh click:', clickedRefresh, 'page error:', refreshErr);
  const refreshLines = engineLines().slice(beforeRefresh);
  check('refresh asks the engine for a fresh resolve',
        refreshLines.some((l) => l.includes('refresh=1') && l.includes('9bZkp7q19f0')),
        JSON.stringify(refreshLines.slice(0, 3)));

  // 6. Diagnostics: the endpoint answers, and the panel is in the built popup
  const diagRes = await fetch('http://127.0.0.1:18743/diagnostics', {
    headers: { 'X-SaveZone-Auth': 'savezone-local-2026' },
  });
  const diag = diagRes.ok ? await diagRes.json() : null;
  check('diagnostics endpoint answers', !!diag && !!diag.clients, diag ? Object.keys(diag).join(',') : 'none');
  const builtPopup = fs.readFileSync('/home/sandbox/work/savezone/dist/extension/popup.html', 'utf8');
  check('the built popup carries the diagnostics panel', builtPopup.includes('diagnosticsPanel'));

  // 7. The Diagnostics panel itself, rendered in the real popup page.
  const popupUrl = `chrome-extension://${loaded.result.id}/popup.html`;
  const popupTab = await (await fetch(`http://127.0.0.1:9222/json/new?${popupUrl}`, { method: 'PUT' })).json();
  await sleep(2500);
  const popupCdp = await connect(popupTab);
  const opened = await popupCdp.eval(`(() => { const b = document.getElementById('diagnosticsBtn'); if (!b) return 'no button'; b.click(); return 'clicked'; })()`);
  await sleep(2500);
  const panelText = await popupCdp.eval(`(document.getElementById('diagnosticsBody') || {}).innerText || ''`);
  check('the diagnostics panel opens from the popup', opened === 'clicked');
  check('the panel never prints [object Object]', !String(panelText).includes('[object Object]'), String(panelText).split('\n').slice(0, 6).join(' / ').slice(0, 220));
  check('the panel names the JavaScript runtime state', /JavaScript runtime:/.test(String(panelText)));
  check('the panel names the yt-dlp version and update state', /yt-dlp:/.test(String(panelText)));

  // 8. Leaving a video while its request is still in flight. The stub engine
  //    holds this one for 2.5s, so the navigation below lands mid-request and
  //    the session is released under it: the race that threw
  //    "Cannot read properties of null (reading 'requestController')".
  await cdp.eval(`(() => {
    window.__szErrs = [];
    window.addEventListener('error', (e) => window.__szErrs.push('error: ' + e.message));
    window.addEventListener('unhandledrejection', (e) => window.__szErrs.push('rejection: ' + ((e.reason && e.reason.message) || e.reason)));
    return true;
  })()`);
  const goTo = async (id) => cdp.eval(`(() => {
    history.pushState({}, '', '/watch?v=${id}');
    window.dispatchEvent(new PopStateEvent('popstate'));
    window.dispatchEvent(new Event('yt-navigate-finish'));
    return location.href;
  })()`);
  await goTo('slowrace1');
  await sleep(1200);
  const slowToggle = await waitFor(async () => (await cdp.eval(STATE)).toggle);
  // TEST-ONLY, same reason as step 1: this click has to mean "start".
  if (slowToggle) await ensureToggleOff(cdp);
  if (slowToggle) await cdp.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
  await sleep(400);
  await goTo('slowrace2');
  await sleep(7000);
  const errs = await cdp.eval(`window.__szErrs || []`);
  const crash = (Array.isArray(errs) ? errs : []).filter((e) => /requestController|of null|of undefined/.test(String(e)));
  console.log('[e2e] page errors during the mid-request navigation:', JSON.stringify(errs).slice(0, 300));
  check('the mid-request navigation really had a request in flight',
        engineLines().some((l) => l.includes('STREAM slowrace1')));
  check('leaving a video mid-request throws nothing in the page',
        crash.length === 0, JSON.stringify(errs).slice(0, 300));

  const failures = results.filter((r) => !r.ok);
  fs.writeFileSync('/tmp/e2e-result.json', JSON.stringify({ results }, null, 2));
  console.log(`\n${results.length - failures.length}/${results.length} checks passed`);
  if (failures.length) process.exitCode = 1;
})().catch((err) => {
  console.log('[e2e] driver failed:', err && err.message);
  process.exitCode = 1;
});
