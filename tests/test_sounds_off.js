// The notification sounds are parked (12 December 2026, to be picked up the
// next morning). Nothing in the live build may play a tone, and the work must
// stay recoverable in sounds/.
const fs = require('fs');
const assert = require('assert/strict');
const path = require('path');

const root = path.join(__dirname, '..');
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');

const popupHtml = read('popup.html');
const popup = read('popup.js');
const background = read('background.js');
const offscreen = read('offscreen.js');
const offscreenHtml = read('offscreen.html');
const server = read('server.py');
const build = read('build_extension.py');

assert.ok(!popupHtml.includes('tones.js'), 'the popup does not load the tones');
assert.ok(!offscreenHtml.includes('tones.js'), 'the offscreen document does not load the tones');
assert.ok(!popupHtml.includes('soundsToggle'), 'the Notification sounds switch is gone');
assert.ok(!popupHtml.includes('soundsHintRow'), 'the sound-failure hint is gone');
assert.ok(!popup.includes('playPickerTone'), 'no picker tone in the popup');
assert.ok(!popup.includes('playPopupOpenTone'), 'no panel tone in the popup');
assert.ok(!popup.includes('notificationSounds'), 'the popup does not read a sound setting');
assert.ok(!popup.includes('requestDownloadWatch'), 'the popup does not start a watch');
assert.ok(!background.includes('WATCH_DOWNLOADS'), 'the background does not watch downloads');
assert.ok(!background.includes('TEST_TONE'), 'the background has no test-tone message');
assert.ok(!background.includes('playNotificationTone'), 'the background plays no tones');
assert.ok(!background.includes('szDownloadWatch'), 'no watch state is kept');
assert.ok(!offscreen.includes("msg.op === 'tone'"), 'the offscreen document has no tone branch');
assert.ok(!server.includes('/downloads/watch'), 'the engine has no watch endpoint');
assert.ok(!server.includes('DOWNLOAD_WATCH_MAX_TIMEOUT'), 'the watch helper is gone too');
assert.ok(!build.includes('"tones.js"'), 'the build does not copy the tones');
assert.ok(!fs.existsSync(path.join(root, 'tones.js')), 'tones.js is not in the build root');

// …and it is all still here, with the instructions to put it back.
for (const name of ['README.md', 'tones.js', 'popup_sounds.js', 'popup.html.snippet',
  'background_sounds.js', 'offscreen_tone.js', 'engine_watch_endpoint.py',
  'test_tones.js', 'test_download_watch.js', 'test_download_watch.py']) {
  assert.ok(fs.existsSync(path.join(root, 'sounds', name)), 'sounds/' + name + ' is kept');
}
const readme = read('sounds/README.md');
assert.ok(readme.includes('Putting it back'), 'the re-wire checklist is written down');
assert.ok(read('sounds/tones.js').includes("popup: [{ freq: 520"), 'the panel tone is preserved');
assert.ok(read('sounds/background_sounds.js').includes('runDownloadWatch'), 'the watch loop is preserved');
assert.ok(read('sounds/engine_watch_endpoint.py').includes('/downloads/watch'), 'the endpoint is preserved');

console.log('PASS: no sound is wired, and all of it is parked in sounds/');
