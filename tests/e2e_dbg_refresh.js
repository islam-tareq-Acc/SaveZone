const fs = require('fs');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function listTargets() { return (await fetch('http://127.0.0.1:9222/json/list')).json(); }
class CDP {
  constructor(url) { this.ws = new WebSocket(url); this.id = 0; this.pending = new Map(); }
  async open() { await new Promise((res, rej) => { this.ws.onopen = res; this.ws.onerror = rej; }); this.ws.onmessage = (ev) => { const m = JSON.parse(ev.data); if (m.id && this.pending.has(m.id)) { this.pending.get(m.id)(m); this.pending.delete(m.id); } }; }
  send(method, params = {}) { const id = ++this.id; return new Promise((res) => { this.pending.set(id, res); this.ws.send(JSON.stringify({ id, method, params })); }); }
  async eval(e) {
    const r = await this.send('Runtime.evaluate', { expression: e, awaitPromise: true, returnByValue: true });
    if (r.result && r.result.exceptionDetails) return 'EXCEPTION: ' + JSON.stringify(r.result.exceptionDetails).slice(0, 200);
    return r.result && r.result.result ? r.result.result.value : undefined;
  }
}
(async () => {
  const v = await (await fetch('http://127.0.0.1:9222/json/version')).json();
  const b = new CDP(v.webSocketDebuggerUrl); await b.open();
  await b.send('Extensions.loadUnpacked', { path: '/home/sandbox/work/savezone/extension' });
  await sleep(1500);
  const pages = await listTargets();
  const swTarget = pages.find((t) => t.type === 'service_worker' && t.url.includes('background.js'));
  const page = pages.find((t) => t.type === 'page');
  const p = new CDP(page.webSocketDebuggerUrl); await p.open();
  await p.send('Page.enable'); await p.send('Runtime.enable');
  if (swTarget) { const s = new CDP(swTarget.webSocketDebuggerUrl); await s.open(); await s.eval(`chrome.storage.local.set({extensionEnabled:true})`); }
  await p.send('Page.navigate', { url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' });
  await sleep(6000);
  console.log('toggle present:', await p.eval(`!!document.querySelector('.ytap-native-toggle-btn')`));
  await p.eval(`document.querySelector('.ytap-native-toggle-btn').click()`);
  await sleep(6000);
  console.log('player text:', String(await p.eval(`(document.querySelector('.yt-audio-player')||{}).innerText || 'none'`)).slice(0, 120));
  const before = fs.readFileSync('/tmp/stub-engine.log', 'utf8').trim().split('\n').length;

  // A: through the popup message
  if (swTarget) {
    const s = new CDP(swTarget.webSocketDebuggerUrl); await s.open();
    const reply = await s.eval(`chrome.tabs.query({active:true,currentWindow:true}).then(t => chrome.tabs.sendMessage(t[0].id, {type:'REFRESH_VIDEO'}))`);
    console.log('message reply:', JSON.stringify(reply).slice(0, 240));
  }
  await sleep(7000);
  console.log('after message:', JSON.stringify(fs.readFileSync('/tmp/stub-engine.log', 'utf8').trim().split('\n').slice(before)));

  // B: through the in-player button
  const before2 = fs.readFileSync('/tmp/stub-engine.log', 'utf8').trim().split('\n').length;
  console.log('refresh button click:', await p.eval(`(() => { const b = document.querySelector('#yt-refresh'); if (!b) return 'missing'; b.click(); return 'clicked'; })()`));
  await sleep(7000);
  console.log('after button:', JSON.stringify(fs.readFileSync('/tmp/stub-engine.log', 'utf8').trim().split('\n').slice(before2)));
})().catch((e) => { console.log('ERR', e.message); process.exitCode = 1; });
