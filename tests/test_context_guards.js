// Every chrome.* call in a content script dies with "Extension context
// invalidated" once the extension is reloaded under an open tab. These checks
// keep the guards in place: one storage read helper, one listener helper, and
// a remote-audio element that fails as a rejected promise instead of throwing.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const root = require('./paths').extension;
const content = fs.readFileSync(path.join(root, 'content.js'), 'utf8');
const remote = fs.readFileSync(path.join(root, 'remote_audio.js'), 'utf8');

// ── content.js: every chrome call goes through a guard ──
const rawGets = content.match(/chrome\.storage\.local\.get\(/g) || [];
assert.equal(rawGets.length, 1, 'only safeStorageGet reads storage directly: ' + rawGets.length);
assert.ok((content.match(/safeStorageGet\(/g) || []).length >= 8, 'storage reads use the guard');
assert.ok((content.match(/safeStorageGetAsync\(/g) || []).length >= 2, 'the awaited read has a guard too');

const rawListeners = content.match(/chrome\.(runtime\.onMessage|storage\.onChanged)\.addListener\(/g) || [];
assert.equal(rawListeners.length, 0, 'listeners register through safeAddListener');
assert.equal((content.match(/safeAddListener\(chrome/g) || []).length, 2, 'both listeners use the guard');

assert.ok(content.includes('function runtimeLastError()'),
  'lastError is read through a guard that cannot fabricate a failure');
assert.equal((content.match(/chrome\.runtime\.lastError/g) || []).length, 1,
  'the only raw lastError read is inside the guard');
assert.ok(content.includes('could not drop the saved format'),
  'the storage.remove is inside a try');
assert.ok(content.includes('function hasExtensionContext()'), 'the context check exists');

// ── remote_audio.js: a dead context rejects, it never throws ──
function loadRemote(chromeStub) {
  const context = vm.createContext({ console, chrome: chromeStub, setTimeout, clearTimeout });
  vm.runInContext(remote, context);
  return context.SaveZoneRemoteAudio;
}

(async () => {
  const broken = {
    runtime: {
      id: 'test-id',
      onMessage: { addListener() { throw new Error('Extension context invalidated'); } },
      sendMessage() { throw new Error('Extension context invalidated'); }
    }
  };
  const RA = loadRemote(broken);
  let constructed = false;
  let instance = null;
  assert.doesNotThrow(() => { instance = new RA.RemoteAudio(); constructed = true; },
    'constructing must not throw on a dead context');
  assert.ok(constructed);

  let threwSync = false;
  let pending = null;
  try {
    pending = instance.play();
  } catch (error) {
    threwSync = true;
  }
  assert.equal(threwSync, false, 'play() returns a promise even when the context is gone');
  await pending.then(
    () => { throw new Error('play() must reject when the background cannot be reached'); },
    (error) => assert.match(String(error && error.message), /context invalidated/i)
  );

  // The probe reports false instead of rejecting.
  assert.equal(await RA.probe(), false, 'probe answers false on a dead context');

  // And a live stub still works end to end.
  const live = {
    runtime: {
      id: 'test-id',
      onMessage: { addListener() {} },
      sendMessage(payload, callback) { callback({ ok: true }); }
    }
  };
  const RA2 = loadRemote(live);
  const live2 = new RA2.RemoteAudio();
  await live2.play();
  assert.ok(true);

  console.log('PASS: chrome calls stay behind their guards');
})().catch((error) => { console.error(error); process.exitCode = 1; });
