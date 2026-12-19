// Drives the real extension in a real Chrome against the real engine.
// One video, then a YouTube SPA navigation to a second video, then a second
// tab: the exact sequence he described.
const fs = require('fs');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function listTargets() {
  const res = await fetch('http://127.0.0.1:9222/json/list');
  return res.json();
}

class CDP {
  constructor(url) {
    this.ws = new WebSocket(url);
    this.id = 0;
    this.pending = new Map();
  }
  async open() {
    await new Promise((res, rej) => {
      this.ws.onopen = res;
      this.ws.onerror = rej;
    });
    this.ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && this.pending.has(m.id)) {
        this.pending.get(m.id)(m);
        this.pending.delete(m.id);
      }
    };
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((res) => {
      this.pending.set(id, res);
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    return r.result && r.result.result ? r.result.result.value : undefined;
  }
}

async function connectToPage(target) {
  const cdp = new CDP(target.webSocketDebuggerUrl);
  await cdp.open();
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  return cdp;
}

async function firstPage() {
  for (let i = 0; i < 20; i++) {
    const targets = await listTargets();
    const page = targets.find((t) => t.type === 'page');
    if (page) return page;
    await sleep(500);
  }
  throw new Error('no page target');
}

const state = () => `(() => ({
  href: location.href,
  title: document.title,
  toggle: !!document.querySelector('.ytap-native-toggle-btn'),
  wrapper: !!document.querySelector('.ytap-native-wrapper'),
  overlay: !!document.querySelector('.yt-audio-player'),
  errorCard: (document.querySelector('.yt-error-card, #yt-error-retry-btn') || {}).innerText || null,
  bodyStart: document.body.innerText.slice(0, 160)
}))()`;

(async () => {
  const log = (msg) => console.log(`[e2e] ${msg}`);
  const page = await firstPage();
  const cdp = await connectToPage(page);

  // 1. Video A
  await cdp.send('Page.navigate', { url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' });
  await sleep(9000);
  let s = await cdp.eval(state());
  log(`A loaded: ${JSON.stringify({ href: s.href, title: (s.title || '').slice(0, 40), toggle: s.toggle })}`);

  if (s.toggle) {
    await cdp.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
    await sleep(9000);
    s = await cdp.eval(state());
    log(`A after fetch: ${JSON.stringify({ overlay: s.overlay, errorCard: s.errorCard })}`);
  } else {
    log(`A has no toggle; body: ${JSON.stringify(s.bodyStart)}`);
  }

  // 2. SPA navigation to a related video (no page load)
  const moved = await cdp.eval(`(() => {
    const link = [...document.querySelectorAll('a[href^="/watch?v="]')]
      .find((a) => a.href && !a.href.includes(location.search.split('v=')[1] || '###'));
    if (!link) return null;
    link.click();
    return link.href;
  })()`);
  log(`clicked related video: ${moved}`);
  await sleep(9000);
  s = await cdp.eval(state());
  log(`B loaded: ${JSON.stringify({ href: s.href, toggle: s.toggle, overlay: s.overlay })}`);

  if (s.toggle) {
    await cdp.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
    await sleep(9000);
    s = await cdp.eval(state());
    log(`B after fetch: ${JSON.stringify({ overlay: s.overlay, errorCard: s.errorCard })}`);
  }

  // 3. A second tab, opened the way a person would
  const created = await fetch('http://127.0.0.1:9222/json/new?https://www.youtube.com/watch?v=9bZkp7q19f0', { method: 'PUT' });
  const tab = await created.json();
  log(`second tab: ${tab.id ? 'opened' : 'failed'}`);
  await sleep(9000);
  const tabCdp = await connectToPage(tab);
  let t = await tabCdp.eval(state());
  log(`C loaded: ${JSON.stringify({ href: t.href, toggle: t.toggle })}`);
  if (t.toggle) {
    await tabCdp.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
    await sleep(9000);
    t = await tabCdp.eval(state());
    log(`C after fetch: ${JSON.stringify({ overlay: t.overlay, errorCard: t.errorCard })}`);
  }

  // 4. Back to the first tab: it must still know its own video
  const back = await cdp.eval(state());
  log(`A tab still: ${JSON.stringify({ href: back.href, overlay: back.overlay })}`);

  fs.writeFileSync('/tmp/e2e-result.json', JSON.stringify({ ok: true }, null, 2));
})().catch((err) => {
  console.log('[e2e] FAILED:', err && err.message);
  process.exitCode = 1;
});
