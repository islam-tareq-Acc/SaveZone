// Why does the content script not inject on the stand-in page?
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function listTargets() { return (await fetch('http://127.0.0.1:9222/json/list')).json(); }

class CDP {
  constructor(url) { this.ws = new WebSocket(url); this.id = 0; this.pending = new Map(); this.events = []; }
  async open() {
    await new Promise((res, rej) => { this.ws.onopen = res; this.ws.onerror = rej; });
    this.ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && this.pending.has(m.id)) { this.pending.get(m.id)(m); this.pending.delete(m.id); }
      else if (m.method) this.events.push(m);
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

(async () => {
  const targets = await listTargets();
  const page = targets.find((t) => t.type === 'page');
  const cdp = new CDP(page.webSocketDebuggerUrl);
  await cdp.open();
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('Log.enable');

  await cdp.send('Page.navigate', { url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' });
  await sleep(12000);

  const probe = await cdp.eval(`(() => {
    const ytap = [...document.querySelectorAll('*')].filter(e => (e.className || '').toString().includes('ytap'));
    const mount = ['#below #above-the-fold', '#below', '#primary-inner #below'].map(sel => {
      const el = document.querySelector(sel);
      const r = el && el.getBoundingClientRect();
      return { sel, found: !!el, w: r ? Math.round(r.width) : 0, h: r ? Math.round(r.height) : 0 };
    });
    return {
      readyState: document.readyState,
      href: location.href,
      ytapCount: ytap.length,
      ytapClasses: ytap.slice(0, 6).map(e => e.className),
      mount,
      hasVideo: !!document.querySelector('video'),
      scriptTags: [...document.scripts].map(s => s.src || 'inline').slice(0, 5),
    };
  })()`);
  console.log('PROBE', JSON.stringify(probe, null, 2));

  const logs = cdp.events
    .filter((e) => e.method === 'Runtime.consoleAPICalled' || e.method === 'Log.entryAdded')
    .map((e) => {
      if (e.method === 'Log.entryAdded') return `[log] ${e.params.entry.text}`;
      const args = (e.params.args || []).map((a) => a.value !== undefined ? a.value : (a.description || a.type)).join(' ');
      return `[console.${e.params.type}] ${args}`;
    })
    .filter((l) => /SaveZone|savezone|ytap|error/i.test(l))
    .slice(0, 25);
  console.log('CONSOLE', JSON.stringify(logs, null, 2));
})().catch((e) => { console.log('FAILED', e && e.message); process.exitCode = 1; });
