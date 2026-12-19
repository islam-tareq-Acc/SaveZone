// The mini player's speed control is three buttons instead of a select, and
// the steps never leave the range the player really supports.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = require('./paths').extension;
const source = fs.readFileSync(path.join(root, 'playback_speed.js'), 'utf8');
const content = fs.readFileSync(path.join(root, 'content.js'), 'utf8');
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'));

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'playback_speed.js' });
const Speed = sandbox.SaveZoneSpeed;

// 1. One step up, one step down.
ok(Speed.next(1, 1) === 1.25, 'one step up from 1x is 1.25x');
ok(Speed.next(1, -1) === 0.75, 'one step down from 1x is 0.75x');
ok(Speed.next(0.5, 1) === 0.75, 'one step up from 0.5x is 0.75x');

// 2. The ends clamp instead of wrapping.
ok(Speed.next(3, 1) === 3, 'the fastest speed stays the fastest');
ok(Speed.next(0.25, -1) === 0.25, 'the slowest speed stays the slowest');

// 3. A speed set outside the list (YouTube's own menu) snaps to the nearest
//    option before stepping, so the two controls never disagree.
ok(Speed.next(1.3, 1) === 1.5, 'an odd speed snaps to the nearest step first');
ok(Speed.reset() === 1, 'reset is 1x');

// 4. The same range the select used to offer.
ok(JSON.stringify(Speed.options)
   === JSON.stringify([0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3]),
   'the old select range is kept');

// 5. The group lives in the injected row between video and title.
ok(/ytap-native-speed/.test(content), 'the native row has a speed group');
ok(/wrapper\.appendChild\(speedGroup\)/.test(content), 'it is part of the row');
ok(!/class="ytap-speed"/.test(content), 'the mini player no longer duplicates it');
ok(/speedDown\.id = 'yt-speed-down'/.test(content), 'the slower button keeps its id');
ok(/speedUp\.id = 'yt-speed-up'/.test(content), 'the faster button keeps its id');
ok(/speedReset\.id = 'yt-speed-reset'/.test(content), 'the reset button keeps its id');
ok(/SaveZoneSpeed\.next\(/.test(content), 'the buttons use the step function');
ok(/SaveZoneSpeed\.reset\(\)/.test(content), 'the reset uses the reset function');

// 6. It shows only while audio mode is on.
ok(/wrapper\.dataset\.speed = enabled \? 'on' : 'off'/.test(content),
   'the toggle state drives visibility');
ok(/\[data-speed="on"\] \.ytap-native-speed/.test(content),
   'CSS hides the group until audio mode is on');

// 7. Nothing depends on the group existing on a page it cannot mount on.
ok(/function syncPlaybackSpeedControls\(\)[\s\S]{0,300}if \(speedReset\)/.test(content),
   'the sync function guards a missing button');

// 8. No page means no feature: content.js only loads on YouTube, but the step
//    file must be there first.
const scripts = (manifest.content_scripts || [])[0].js || [];
ok(scripts.includes('playback_speed.js'), 'the manifest loads the step file');
ok(scripts.indexOf('playback_speed.js') < scripts.indexOf('content.js'),
   'it loads before content.js');

if (process.exitCode) console.log('FAILED');
else console.log(`ok ${pass} checks`);
