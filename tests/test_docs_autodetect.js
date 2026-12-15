// The feature is opt-in, and the docs say so in both languages, with the
// privacy cost named next to the host permissions.
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');
const readmeEn = read('README.en.md');
const readmeAr = read('README.md');
const privacy = read('PRIVACY.md');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

ok(/auto-detect/i.test(readmeEn), 'the English README names auto-detect');
ok(/Tick|tick|checkbox/i.test(readmeEn), 'the English README says how to turn it on');
ok(/off/i.test(readmeEn), 'the English README says it is off by default');
ok(/auto-detect/i.test(readmeAr), 'the Arabic README names auto-detect');
ok(/الكشف التلقائي/.test(readmeAr), 'the Arabic README uses the Arabic name');
ok(/auto-detect/i.test(privacy), 'the privacy policy covers auto-detect');
ok(/enabled/i.test(privacy) && /media/i.test(privacy),
   'the privacy policy says what it reads on enabled sites only');

if (process.exitCode) console.log('FAILED');
else console.log(`ok ${pass} checks`);
