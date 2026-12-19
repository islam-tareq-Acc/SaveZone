// The session can disappear in the middle of a request.
//
// "Uncaught (in promise) TypeError: Cannot read properties of null (reading
// 'requestController')" at content.js:4386 was a stream request that outlived
// its session: the page navigated while fetchStreamUrl was still waiting, the
// session was released, and the code then read through the global it had
// already lost. This pins the fix and audits the whole file for the same
// mistake elsewhere.
const fs = require('fs');
const path = require('path');

const content = fs.readFileSync(path.join(__dirname, '..', 'src', 'extension', 'content.js'), 'utf8');

let pass = 0;
function ok(cond, name, detail) {
  if (cond) { pass++; } else {
    console.log('FAIL:', name, detail === undefined ? '' : ':: ' + detail);
    process.exitCode = 1;
  }
}

// 1. The request block holds its own session and stops when it is gone.
ok(/const requestSession = activeSession;/.test(content),
   'the request block captures the session it belongs to');
ok(/if \(!requestSession\) \{[\s\S]{0,160}return;/.test(content),
   'a released session ends the block instead of throwing');
ok(/requestSession\.requestController = new AbortController\(\)/.test(content),
   'the controller is created on that session');
ok(/streamData = await fetchStreamUrl\(videoId, formatId, requestSession\.requestController, audioLang\)/.test(content),
   'the request uses that session controller');
ok(/const requestAborted = requestSession\.requestController\?\.signal\?\.aborted === true;/.test(content),
   'the abort check reads through the held session, safely');
ok(/if \(activeSession === requestSession\) setSessionStreamState\(state\);/.test(content),
   'state changes only land on this session, never on a newer one');

// 2. The exact reads that threw are gone.
ok(!/activeSession\.requestController\?\.signal/.test(content),
   'no abort read goes through the global any more');
ok(!/activeSession\.requestController = new AbortController\(\)/.test(content),
   'no controller is created on the global any more');
ok(!/requestController=\$\{!!activeSession\.requestController\}/.test(content),
   'the debug line does not read the global any more');

// 3. The audit: every remaining `activeSession.<field>` read sits behind a
//    guard in the same breath. This is what would have caught the crash.
const direct = /activeSession\.[A-Za-z_$]+/g;
const guard = /activeSession\?\.|!activeSession|activeSession &&|activeSession ===|activeSession !==/;
const unguarded = [];
let match;
while ((match = direct.exec(content)) !== null) {
  const before = content.slice(Math.max(0, match.index - 200), match.index);
  if (!guard.test(before)) {
    const line = content.slice(0, match.index).split('\n').length;
    unguarded.push(`line ${line}: ${match[0]}`);
  }
}
ok(unguarded.length === 0, 'every direct activeSession read is guarded', unguarded.join(' | '));

console.log(`session null guard: ${pass} checks passed`);
