// A stale YouTube player is refreshed once by SaveZone, and no raw HTTP body
// ever becomes the message on screen.
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const src = fs.readFileSync(path.join(root, 'content.js'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

// 1. The engine's stale-player answer has a mapper entry with a reload action.
ok(/PAGE_STALE:\s*\{/.test(src), 'PAGE_STALE has its own card');
ok(/action:\s*'reload'/.test(src), 'the stale card asks for a reload');
ok(/function engineFailureCode\(/.test(src), 'engineFailureCode exists');
ok(/function describeEngineFailure\(/.test(src), 'describeEngineFailure exists');
ok(/needs to be reloaded\|reload the page\|player response is stale/.test(src),
   'the mapper recognises YouTube\'s own wording');

// 2. The stale answer is retried once, by us, before anything is shown.
ok(/staleRetryUsed/.test(src), 'the stale retry happens at most once per request');
ok(/setTimeout\(resolve, 1200\)/.test(src), 'the retry waits before asking again');
ok(/fresh=1/.test(src), 'the retry is a distinct request');
ok(/engineFailureCode\(failureText\) === 'PAGE_STALE'/.test(src), 'the retry is triggered by the stale code');

// 3. The leak that put a JSON body on his screen is closed.
ok(!/lastUserFacingError\.message = detail/.test(src), 'the raw detail no longer overwrites the card');
ok(!/Server returned \$\{failureStatus\}: \$\{failureText/.test(src), 'the console no longer prints the raw body');
ok(/describeEngineFailure\(failureStatus, detail \|\| failureText\)/.test(src),
   'the card is built from the code or a cleaned sentence');

// 4. Cleaned sentences keep internals out.
ok(/if \(\/\^\[\{\[\]\/\.test\(raw\)\) return '';/.test(src), 'JSON is never shown as a sentence');
ok(/--\[a-z\]\|traceback\|yt_dlp/.test(src), 'flags and tracebacks are filtered out of a sentence');

// 5. The reload button is real.
ok(/retryBtn\.textContent = 'Reload the page'/.test(src), 'the primary button says what it does');
ok(/errorInfo\.action === 'reload'/.test(src), 'the button switches on the action');

console.log(`stale player: ${pass} checks passed`);

// 6. The three real-world ways this fires are all covered.
const extChecks = [
  [/EXTENSION_STALE:\s*\{/, 'an extension reload has its own card'],
  [/extension context invalidated|message port closed|receiving end does not exist/, 'the invalidated-context error is recognised'],
  [/staleRetryUsed/, 'a long idle tab gets one automatic retry'],
];
extChecks.forEach(([re, name]) => ok(re.test(src), name));
console.log(`stale player (all causes): ${pass} checks passed`);

// 7. The audit: no panel, toast or caption bar prints a raw engine detail.
const popupSrc = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');
ok(!/showToast\([^)]*data\.detail/.test(popupSrc), 'no toast prints a raw detail');
ok(!/new Error\(data\.detail/.test(popupSrc), 'no thrown error carries a raw detail');
ok(/translateEngineError\(parsed && parsed\.detail\)/.test(popupSrc), 'the formats table maps the detail');
ok(/translate(?:Engine|Link)Error\(err\.detail/.test(popupSrc), 'the link panel maps the detail');
ok(/translateEngineError\(data\.detail\)/.test(popupSrc), 'the playlist and session paths map the detail');
ok(/cleanEngineSentence\(detail\)/.test(src), 'the caption bar uses a cleaned sentence');
console.log(`raw detail audit: ${pass} checks passed`);
