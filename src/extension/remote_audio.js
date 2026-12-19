/* SaveZone RemoteAudio: an <audio>-like object whose real element lives in an
 * extension-origin offscreen document. YouTube (an https page) then never has
 * to load http://127.0.0.1 media itself, which Brave's local-network and
 * Shields rules can block. Only the members content.js uses are implemented. */
(function (root) {
  'use strict';
  const EVENTS = ['play', 'pause', 'canplay', 'waiting', 'stalled', 'playing', 'seeking',
    'seeked', 'timeupdate', 'ended', 'error', 'loadedmetadata', 'durationchange'];
  const registry = new Map();
  let listening = false;

  function hasContext() {
    try {
      return Boolean(root.chrome && chrome.runtime && chrome.runtime.id);
    } catch (e) {
      return false;
    }
  }

  function lastRuntimeError() {
    try {
      return (root.chrome && chrome.runtime && chrome.runtime.lastError) || null;
    } catch (e) {
      return { message: 'Extension context invalidated' };
    }
  }

  function ensureListener() {
    if (listening || !hasContext() || !chrome.runtime.onMessage) return;
    try {
      chrome.runtime.onMessage.addListener((msg) => {
        if (!msg || msg.type !== 'RA_EVT') return false;
        const inst = registry.get(msg.id);
        if (inst) inst._onEvent(msg.event, msg.state || {});
        return false;
      });
      listening = true;
    } catch (e) {
      // A reloaded extension leaves this page without a runtime to listen on.
    }
  }

  function sendCommand(payload) {
    return new Promise((resolve, reject) => {
      try {
        chrome.runtime.sendMessage(payload, (res) => {
          const lastError = lastRuntimeError();
          if (lastError || !res) {
            reject(new Error((lastError && lastError.message) || 'No response from SaveZone background'));
          } else {
            resolve(res);
          }
        });
      } catch (e) { reject(e); }
    });
  }

  let counter = 0;
  class RemoteAudio {
    constructor() {
      ensureListener();
      this.isRemote = true;
      this.id = 'ra' + Date.now().toString(36) + (counter++);
      this.dataset = {};
      this._src = '';
      this._listeners = new Map();
      this._s = { currentTime: 0, duration: NaN, paused: true, readyState: 0, error: null,
        volume: 1, muted: false, playbackRate: 1 };
      registry.set(this.id, this);
    }
    get src() { return this._src; }
    set src(v) {
      this._src = String(v || '');
      this._s.readyState = 0; this._s.error = null; this._s.duration = NaN; this._s.currentTime = 0;
      this._cmd('src', this._full()).catch((e) => this._fail(e));
    }
    getAttribute(n) { return n === 'src' ? (this._src || null) : null; }
    removeAttribute(n) {
      if (n !== 'src') return;
      this._src = ''; this._s.readyState = 0; this._s.paused = true;
      this._cmd('destroy', {}).catch(() => {});
    }
    load() {}
    get currentTime() { return this._s.currentTime; }
    set currentTime(v) {
      const t = Number(v); if (!isFinite(t)) return;
      this._s.currentTime = t; this._cmd('seek', { currentTime: t }).catch(() => {});
    }
    get duration() { return this._s.duration; }
    get paused() { return this._s.paused; }
    get readyState() { return this._s.readyState; }
    get error() { return this._s.error; }
    get volume() { return this._s.volume; }
    set volume(v) { this._s.volume = v; this._cmd('props', { volume: v }).catch(() => {}); }
    get muted() { return this._s.muted; }
    set muted(v) { this._s.muted = !!v; this._cmd('props', { muted: !!v }).catch(() => {}); }
    get playbackRate() { return this._s.playbackRate; }
    set playbackRate(v) { this._s.playbackRate = v; this._cmd('props', { playbackRate: v }).catch(() => {}); }
    play() {
      this._s.paused = false;
      return this._cmd('play', {}).then(() => undefined);
    }
    pause() { this._s.paused = true; this._cmd('pause', {}).catch(() => {}); }
    addEventListener(type, fn, opts) {
      if (!this._listeners.has(type)) this._listeners.set(type, []);
      this._listeners.get(type).push({ fn, once: !!(opts && opts.once) });
    }
    removeEventListener(type, fn) {
      const list = this._listeners.get(type); if (!list) return;
      this._listeners.set(type, list.filter((l) => l.fn !== fn));
    }
    _full() {
      return { src: this._src, currentTime: this._s.currentTime, volume: this._s.volume,
        muted: this._s.muted, playbackRate: this._s.playbackRate, paused: this._s.paused };
    }
    _fail(e) {
      this._s.error = { code: 4, message: String((e && e.message) || e) };
      this._dispatch('error');
    }
    _onEvent(event, st) {
      if (!this._src && event !== 'error') return;
      Object.assign(this._s, {
        currentTime: typeof st.currentTime === 'number' ? st.currentTime : this._s.currentTime,
        duration: typeof st.duration === 'number' ? st.duration : this._s.duration,
        paused: typeof st.paused === 'boolean' ? st.paused : this._s.paused,
        readyState: typeof st.readyState === 'number' ? st.readyState : this._s.readyState,
        error: st.error || null
      });
      this._dispatch(event);
    }
    _dispatch(type) {
      const list = (this._listeners.get(type) || []).slice();
      for (const l of list) {
        if (l.once) this.removeEventListener(type, l.fn);
        try { l.fn({ type, target: this }); } catch (e) { /* listener errors stay isolated */ }
      }
    }
    async _cmd(op, data) {
      let res = await sendCommand({ type: 'RA_CMD', op, id: this.id, ...data });
      if (res.lost && (op === 'play' || op === 'seek') && this._src) {
        // The offscreen page was closed (Chrome closes it after ~30 s without audio).
        await sendCommand({ type: 'RA_CMD', op: 'src', id: this.id, ...this._full(), restore: true });
        res = await sendCommand({ type: 'RA_CMD', op, id: this.id, ...data });
      }
      if (!res.ok) throw new Error(res.error || 'Audio command failed');
      return res;
    }
  }

  async function probe() {
    try { const r = await sendCommand({ type: 'RA_CMD', op: 'probe', id: 'probe' }); return !!r.ok; }
    catch (e) { return false; }
  }

  root.SaveZoneRemoteAudio = { RemoteAudio, probe, EVENTS };
})(typeof globalThis !== 'undefined' ? globalThis : self);
