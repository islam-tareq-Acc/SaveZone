// Notification tones: generated, loud enough to hear, played as a media
// element (an offscreen document may play one without a gesture; a fresh
// AudioContext there stays suspended), and wired where they are needed.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = path.join(__dirname, '..');
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');
const tones = read('tones.js');
const popup = read('popup.js');
const popupHtml = read('popup.html');
const offscreen = read('offscreen.js');
const offscreenHtml = read('offscreen.html');
const background = read('background.js');
const build = read('build_extension.py');

function parseWav(buffer) {
  const view = new DataView(buffer);
  const tag = (offset) => String.fromCharCode(
    view.getUint8(offset), view.getUint8(offset + 1), view.getUint8(offset + 2), view.getUint8(offset + 3));
  assert.equal(tag(0), 'RIFF', 'a RIFF container');
  assert.equal(tag(8), 'WAVE', 'a WAV file');
  assert.equal(tag(36), 'data', 'a data chunk');
  const channels = view.getUint16(22, true);
  const rate = view.getUint32(24, true);
  const bits = view.getUint16(34, true);
  const length = view.getUint32(40, true);
  const samples = length / 2;
  let peak = 0;
  for (let i = 0; i < samples; i += 1) {
    peak = Math.max(peak, Math.abs(view.getInt16(44 + i * 2, true)));
  }
  return { channels, rate, bits, samples, peak, seconds: samples / rate };
}

function makeContext({ playRejects = false, withAudio = true } = {}) {
  const captured = { buffers: [], played: [], oscillators: 0 };
  class FakeAudio {
    constructor(src) {
      this.src = src;
      this.volume = 1;
      captured.played.push(this);
    }
    play() {
      return playRejects ? Promise.reject(new Error('NotAllowedError')) : Promise.resolve();
    }
  }
  class FakeBlob {
    constructor(parts) { captured.buffers.push(parts[0]); }
  }
  const sandbox = {
    console,
    Blob: FakeBlob,
    URL: { createObjectURL: () => 'blob:savezone-tone' },
    btoa: (text) => Buffer.from(text, 'binary').toString('base64'),
  };
  if (withAudio) sandbox.Audio = FakeAudio;
  class FakeOsc {
    constructor() { this.frequency = { setValueAtTime: () => {} }; captured.oscillators += 1; }
    connect() { return this; }
    start() {}
    stop() {}
  }
  class FakeGain {
    constructor() { this.gain = { setValueAtTime: () => {}, exponentialRampToValueAtTime: () => {} }; }
    connect() { return this; }
  }
  sandbox.AudioContext = class {
    constructor() { this.state = 'running'; this.currentTime = 0; this.destination = {}; }
    createOscillator() { return new FakeOsc(); }
    createGain() { return new FakeGain(); }
    resume() { return Promise.resolve(); }
  };
  return { context: vm.createContext(sandbox), captured };
}

(async () => {
  {
    const { context, captured } = makeContext();
    vm.runInContext(tones, context);
    const SZ = context.SZ_TONES;
    assert.ok(SZ, 'tones.js exposes SZ_TONES');
    assert.ok(SZ.VOLUME >= 0.25, 'volume is loud enough to hear: ' + SZ.VOLUME);

    assert.equal(SZ.play('done'), true, 'the completion tone plays');
    const wav = parseWav(captured.buffers[0]);
    assert.equal(wav.channels, 1, 'mono');
    assert.equal(wav.rate, 44100, '44.1 kHz');
    assert.equal(wav.bits, 16, '16-bit samples');
    assert.ok(wav.seconds >= 0.3, 'long enough to be heard: ' + wav.seconds.toFixed(2) + 's');
    assert.ok(wav.peak > 0.5 * 32767, 'the samples are near full scale: ' + wav.peak);

    const element = captured.played[0];
    assert.equal(element.volume, SZ.VOLUME, 'the element is turned down to the set volume');
    assert.match(String(element.src), /^(blob:|data:audio\/wav)/, 'the tone is a generated source');

    assert.equal(SZ.play('formats'), true);
    const single = parseWav(captured.buffers[1]);
    assert.ok(single.seconds < wav.seconds, 'the picker tone is shorter than the completion tone');

    // the panel opening has its own note, lower than the picker's
    assert.ok(SZ.TONES.popup && SZ.TONES.popup.length === 1, 'one note when the panel opens');
    assert.ok(SZ.TONES.popup[0].freq < SZ.TONES.formats[0].freq, 'lower than the picker tone');
    assert.equal(SZ.play('popup'), true);
    assert.equal(parseWav(captured.buffers[2]).seconds, single.seconds, 'same short length');
  }

  {
    const { context, captured } = makeContext({ playRejects: true });
    vm.runInContext(tones, context);
    context.SZ_TONES.play('done');
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(captured.oscillators, 2, 'both notes are played by the fallback');
    assert.match(context.SZ_TONES.lastError(), /NotAllowed/, 'the reason is kept');
  }

  {
    const { context, captured } = makeContext({ withAudio: false });
    vm.runInContext(tones, context);
    assert.equal(context.SZ_TONES.play('formats'), true);
    assert.equal(captured.oscillators, 1);
  }

  assert.ok(popupHtml.includes('tones.js'), 'the popup loads tones.js (it did not, so its tone could not play)');
  assert.ok(offscreenHtml.includes('tones.js'), 'the offscreen document loads the tones');
  assert.ok(offscreen.includes("msg.op === 'tone'"), 'the offscreen document answers a tone request');
  assert.ok(offscreen.includes('reason: played'), 'it reports why a tone did not play');
  assert.ok(background.includes("toOffscreen({ op: 'tone', kind })"), 'the tone plays from the offscreen document');
  assert.ok(background.includes("message.type === 'TEST_TONE'"), 'the switch can test the real path');
  assert.ok(background.includes('notificationSoundError'), 'a failure is kept where the popup can show it');
  assert.ok(background.includes('notificationSoundsEnabled'), 'the background respects the setting');
  assert.ok(popup.includes('playPickerTone()'), 'the popup plays a tone when the list opens');
  assert.ok(popup.includes("sendMessage({ type: 'TEST_TONE', kind: 'done' })"), 'the switch tests the offscreen path');
  assert.ok(popup.includes("szT('sounds_failed')"), 'a blocked sound is explained, not silent');
  assert.ok(popup.includes("sendMessage({ type: 'WATCH_DOWNLOADS', fresh: !!fresh })"),
    'the popup asks the background to watch, and says whether a download just started');
  assert.ok(popup.includes("SZ_TONES.play('popup')"), 'the panel plays a tone when it opens');
  assert.ok(popup.includes('popupTonePlayed'), 'the open tone has a once-per-open guard');
  assert.ok(popup.includes('setTimeout(playPopupOpenTone, 300)'), 'a slow storage read cannot silence it');
  assert.ok(read('popup.html').includes('id="soundsToggle"'), 'the settings panel has the switch');
  assert.ok(read('i18n.js').includes('sounds_failed'), 'the explanation is translated');
  assert.ok(build.includes('"tones.js"'), 'the build copies tones.js');

  console.log('PASS: tones are generated, audible, and wired where they play');
})().catch((error) => { console.error(error); process.exitCode = 1; });
