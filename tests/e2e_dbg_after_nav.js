// After a client-side navigation, why does the refresh button not reach the
// engine? Count the players, click the visible one, and watch the engine.
const fs = require('fs');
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
  send(method, params = {}) { const id = ++this.id; return new Promise((res) => { this.pending.set(id, res); this.ws.send(JSON.stringify({ id, method, params })); }); }
  async eval(e) {
    const r = await this.send('Runtime.evaluate', { expression: e, awaitPromise: true, returnByValue: true });
    if (r.result && r.result.exceptionDetails) return 'EXC: ' + JSON.stringify(r.result.exceptionDetails).slice(0, 160);
    return r.result && r.result.result ? r.result.result.value : undefined;
  }
}
const logLines = () => { try { return fs.readFileSync('/tmp/stub-engine.log', 'utf8').trim().split('\n'); } catch (e) { return []; } };

(async () => {
  const v = await (await fetch('http://127.0.0.1:9222/json/version')).json();
  const b = new CDP(v.webSocketDebuggerUrl); await b.open();
  await b.send('Extensions.loadUnpacked', { path: '/home/sandbox/work/savezone/extension' });
  await sleep(1500);
  const pages = await listTargets();
  const swT = pages.find((t) => t.type === 'service_worker' && t.url.includes('background.js'));
  const page = pages.find((t) => t.type === 'page');
  const p = new CDP(page.webSocketDebuggerUrl); await p.open();
  await p.send('Page.enable'); await p.send('Runtime.enable');
  if (swT) { const s = new CDP(swT.webSocketDebuggerUrl); await s.open(); await s.eval(`chrome.storage.local.set({extensionEnabled:true})`); }

  await p.send('Page.navigate', { url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' });
  await sleep(6000);
  await p.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
  await sleep(7000);

  await p.eval(`(() => { history.pushState({}, '', '/watch?v=9bZkp7q19f0'); window.dispatchEvent(new PopStateEvent('popstate')); window.dispatchEvent(new Event('yt-navigate-finish')); })()`);
  await sleep(2000);
  await p.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
  await sleep(8000);

  const survey = await p.eval(`(() => {
    const players = [...document.querySelectorAll('.yt-audio-player')];
    const refreshes = [...document.querySelectorAll('#yt-refresh')];
    return {
      players: players.length,
      visiblePlayers: players.filter(el => el.offsetParent !== null).length,
      refreshButtons: refreshes.length,
      visibleRefresh: refreshes.filter(el => el.offsetParent !== null).length,
      href: location.href
    };
  })()`);
  console.log('survey:', JSON.stringify(survey));

  const before = logLines().length;
  const clicked = await p.eval(`(() => {
    const btns = [...document.querySelectorAll('#yt-refresh')];
    const target = btns.find(b => b.offsetParent !== null) || btns[btns.length - 1];
    if (!target) return 'no button';
    target.click();
    return 'clicked ' + btns.length;
  })()`);
  console.log('click:', clicked);
  await sleep(10000);
  console.log('engine after click:', JSON.stringify(logLines().slice(before)));

  const consoleErrors = p.events
    .filter((e) => e.method === 'Runtime.consoleAPICalled')
    .map((e) => (e.params.args || []).map((a) => a.value || a.description || '').join(' '))
    .filter((t) => /SaveZone/i.test(t))
    .slice(-25);
  console.log('page console:', JSON.stringify(consoleErrors));
})().catch((e) => { console.log('ERR', e.message); process.exitCode = 1; });
