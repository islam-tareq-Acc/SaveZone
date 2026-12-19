// player_support.js: media command sequencing (the play() promise must never
// surface as an uncaught AbortError, and a real failure must still reject) and
// the floating player's on-screen maths.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = require('./paths').extension;
const source = fs.readFileSync(path.join(root, 'player_support.js'), 'utf8');
const contentSource = fs.readFileSync(path.join(root, 'content.js'), 'utf8');

const context = vm.createContext({ console });
vm.runInContext(source, context);
const PS = context.SaveZonePlayerSupport;
// Values built inside the vm have that context's prototypes, so compare shape.
const same = (actual, expected, msg) => assert.equal(JSON.stringify(actual), JSON.stringify(expected), msg);
assert.ok(PS, 'player_support.js exposes SaveZonePlayerSupport');

function makeElement() {
  const el = {
    paused: true,
    pauseCalls: 0,
    settle: null,
    play() {
      el.paused = false;
      return new Promise((resolve, reject) => { el.settle = { resolve, reject }; });
    },
    pause() { el.paused = true; el.pauseCalls += 1; }
  };
  return el;
}

(async () => {
  const logs = [];
  const log = (...args) => logs.push(args.join(' '));

  // A play() that lands normally.
  {
    const mc = PS.createMediaControl(log);
    const el = makeElement();
    const promise = mc.play(el, 'plain');
    el.settle.resolve();
    assert.equal(await promise, 'played');
  }

  // A newer pause() interrupts the play(): stale, not an error.
  {
    const mc = PS.createMediaControl(log);
    const el = makeElement();
    const promise = mc.play(el, 'interrupted');
    mc.pause(el, 'user-paused');
    el.settle.reject({ name: 'AbortError', message: 'The play() request was interrupted by a call to pause()' });
    assert.equal(await promise, 'superseded', 'stale play is reported, not thrown');
    assert.equal(el.pauseCalls, 1);
  }

  // A newer play() supersedes an older one.
  {
    const mc = PS.createMediaControl(log);
    const first = makeElement();
    const second = makeElement();
    const p1 = mc.play(first, 'first');
    const p2 = mc.play(second, 'second');
    first.settle.reject({ name: 'AbortError' });
    second.settle.resolve();
    assert.equal(await p1, 'superseded');
    assert.equal(await p2, 'played');
  }

  // Aborted with no newer command: still swallowed, but reported as aborted.
  {
    const mc = PS.createMediaControl(log);
    const el = makeElement();
    const promise = mc.play(el, 'orphan-abort');
    el.settle.reject({ name: 'AbortError' });
    assert.equal(await promise, 'aborted');
  }

  // Autoplay refusal is an outcome, not a crash.
  {
    const mc = PS.createMediaControl(log);
    const el = makeElement();
    const promise = mc.play(el, 'blocked');
    el.settle.reject({ name: 'NotAllowedError' });
    assert.equal(await promise, 'blocked');
  }

  // Real failures still reject so callers can react (refetch the stream).
  {
    const mc = PS.createMediaControl(log);
    const el = makeElement();
    const promise = mc.play(el, 'dead-url');
    el.settle.reject({ name: 'NotSupportedError' });
    await assert.rejects(promise, (e) => e.name === 'NotSupportedError');
  }
  {
    const mc = PS.createMediaControl(log);
    const el = makeElement();
    const promise = mc.play(el, 'type-error');
    el.settle.reject(new TypeError('boom'));
    await assert.rejects(promise, TypeError);
  }
  {
    const mc = PS.createMediaControl(log);
    const el = { play() { throw new Error('sync boom'); }, pause() {} };
    await assert.rejects(mc.play(el, 'sync'), /sync boom/);
  }

  // Degenerate inputs.
  {
    const mc = PS.createMediaControl(log);
    assert.equal(await mc.play(null, 'none'), 'no-element');
    assert.equal(await mc.play({ play: () => undefined, pause() {} }, 'legacy'), 'played');
  }

  // Every AbortError above was explained in the log, never left unhandled.
  assert.ok(logs.some((l) => l.includes('superseded')), 'stale play is logged');

  // ── Floating player maths ──
  const viewport = { width: 800, height: 600 };
  same(PS.clampDelta({ left: 100, right: 400, top: 100, bottom: 300, width: 300, height: 200 }, viewport, 8), { dx: 0, dy: 0 });
  same(PS.clampDelta({ left: 600, right: 900, top: 500, bottom: 700, width: 300, height: 200 }, viewport, 8), { dx: -108, dy: -108 });
  same(PS.clampDelta({ left: -20, right: 280, top: -30, bottom: 170, width: 300, height: 200 }, viewport, 8), { dx: 28, dy: 38 });
  same(PS.clampDelta({ left: 0, right: 900, top: 0, bottom: 700, width: 900, height: 700 }, viewport, 8), { dx: 8, dy: 8 });

  // Position survives a viewport change: same relative place, still on screen.
  const base = { left: 500, top: 400, width: 300, height: 200 };
  const fractions = PS.toFractions({ left: 400, top: 350, width: 300, height: 200 }, viewport);
  same(fractions, { nx: 550 / 800, ny: 450 / 600 });
  const bigger = PS.fromFractions(fractions.nx, fractions.ny, base, { width: 1200, height: 900 }, 8);
  same(bigger, { x: 175, y: 175 }, 'same relative spot in a bigger window');
  const smaller = PS.fromFractions(fractions.nx, fractions.ny, { left: 200, top: 200, width: 300, height: 200 }, { width: 500, height: 400 }, 8);
  assert.ok(200 + smaller.x >= 8 && 200 + smaller.x + 300 <= 492, 'clamped inside a smaller window: ' + JSON.stringify(smaller));
  assert.ok(200 + smaller.y >= 8 && 200 + smaller.y + 200 <= 392, 'clamped vertically: ' + JSON.stringify(smaller));

  // ── content.js uses the helper everywhere ──
  const rawPlay = contentSource.match(/\.play\(\)/g) || [];
  const rawPause = contentSource.match(/\.pause\(\)/g) || [];
  assert.ok(rawPlay.length <= 1, 'content.js does not call play() directly: ' + rawPlay.length);
  assert.ok(rawPause.length <= 1, 'content.js does not call pause() directly: ' + rawPause.length);
  assert.ok((contentSource.match(/playMedia\(/g) || []).length >= 7, 'content.js routes plays through playMedia');
  assert.ok((contentSource.match(/pauseMedia\(/g) || []).length >= 14, 'content.js routes pauses through pauseMedia');
  assert.ok(contentSource.includes("resetTabAudio('content-start')"), 'a new document resets the tab audio');
  assert.ok(contentSource.includes("resetTabAudio('pagehide')"), 'unload resets the tab audio');
  assert.ok(contentSource.includes('repositionMiniplayer'), 'the floating player re-anchors');

  // ── A format the video does not offer must be recognised and retried ──
  assert.equal(PS.isFormatErrorDetail('{"detail":"ERROR: [youtube] X: Requested format is not available. Use --list-formats"}'), true);
  assert.equal(PS.isFormatErrorDetail('Requested format not available'), true);
  assert.equal(PS.isFormatErrorDetail('No video formats found'), true);
  assert.equal(PS.isFormatErrorDetail('No audio format found for this video'), true);
  assert.equal(PS.isFormatErrorDetail('This video does not offer that format. Pick another quality.'), true);
  assert.equal(PS.isFormatErrorDetail('This video has no downloadable formats.'), true);
  assert.equal(PS.isFormatErrorDetail('This video has no audio track to download.'), true);
  assert.equal(PS.isFormatErrorDetail('ERROR: [youtube] X: This video is unavailable'), false);
  assert.equal(PS.isFormatErrorDetail('{"detail":"HTTP Error 403"}'), false);
  assert.equal(PS.isFormatErrorDetail(''), false);
  assert.equal(PS.isFormatErrorDetail(null), false);
  // Only a requested format can be fixed by asking again without it.
  assert.equal(PS.isRetryableFormatDetail('{"detail":"Requested format is not available"}'), true);
  assert.equal(PS.isRetryableFormatDetail('This video does not offer that format. Pick another quality.'), true);
  assert.equal(PS.isRetryableFormatDetail('No audio format found for this video'), false);
  assert.equal(PS.isRetryableFormatDetail('This video has no audio track to download.'), false);
  assert.equal(PS.isRetryableFormatDetail('{"detail":"HTTP Error 403"}'), false);
  assert.ok(contentSource.includes('isRetryableFormatDetail'), 'fetchStreamUrl only retries a requested format');
  assert.ok(contentSource.includes('PS.isFormatErrorDetail'), 'fetchStreamUrl recognises the format error');
  assert.ok(contentSource.includes('retrying with the engine default'), 'fetchStreamUrl retries once without a format id');

  console.log('PASS: play() promises are sequenced and the floating player maths holds');
})().catch((e) => { console.error(e); process.exitCode = 1; });
