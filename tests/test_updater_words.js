// The panel's updater line, in words.
//
// He was shown "updater: rolled_back" and nothing else: a code, with no
// version and no reason, on the one screen meant to explain what is wrong.
// These assertions run the real formatter functions out of popup.js.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');

const popup = fs.readFileSync(path.join(__dirname, '..', 'src', 'extension', 'popup.js'), 'utf8');

function extract(name) {
  const start = popup.indexOf('function ' + name + '(');
  assert.ok(start >= 0, name + ' exists in popup.js');
  const open = popup.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < popup.length; i++) {
    if (popup[i] === '{') depth++;
    else if (popup[i] === '}') {
      depth--;
      if (depth === 0) return popup.slice(start, i + 1);
    }
  }
  throw new Error('unbalanced braces in ' + name);
}

const ctx = vm.createContext({});
for (const name of ['szUpdaterWord', 'szRollbackLine', 'szYtdlpLine']) {
  vm.runInContext(extract(name), ctx);
}

// 1. No raw code reaches the screen.
assert.equal(ctx.szUpdaterWord('rolled_back'), 'rolled back');
assert.equal(ctx.szUpdaterWord('up-to-date'), 'up to date');
assert.equal(ctx.szUpdaterWord('updated'), 'updated');
assert.equal(ctx.szUpdaterWord('no-backup').includes('_'), false, 'no-backup is spelled out');
assert.equal(ctx.szUpdaterWord('some_new_code'), 'some new code', 'an unknown code is still readable');

// 2. A rollback names the release it tried, what it is still on, and why.
const rolledBack = ctx.szYtdlpLine({
  ytdlp: {
    version: '2026.12.6',
    stale: true,
    update: {
      latest: '2026.12.12',
      last_result: 'rolled_back',
      rolled_back_to: '2026.12.6',
      last_error: 'ERROR: No matching distribution found for yt-dlp==2026.12.12',
      last_error_stage: 'install',
    },
  },
});
assert.ok(rolledBack.includes('2026.12.12'), 'the release it tried is named: ' + rolledBack);
assert.ok(rolledBack.includes('2026.12.6'), 'what it is still on is named: ' + rolledBack);
assert.ok(rolledBack.includes('No matching distribution found'), 'the reason is on screen: ' + rolledBack);
assert.ok(!rolledBack.includes('rolled_back'), 'no code on screen: ' + rolledBack);
assert.ok(!rolledBack.includes('[object Object]'), 'no object on screen: ' + rolledBack);

// 3. A check that died shows its reason too, not just the word "failed".
const crashed = ctx.szYtdlpLine({
  ytdlp: { version: '2026.12.6', update: {
    latest: '2026.12.12', last_result: 'failed',
    last_error: "the update check itself failed: PermissionError: PermissionError(13, 'Permission denied')",
  } },
});
assert.ok(crashed.includes('the update check itself failed'), 'a crash carries its reason: ' + crashed);
assert.ok(!crashed.includes('_'), 'no code on screen: ' + crashed);

// 4. A rollback with no recorded reason says so instead of pretending.
const noReason = ctx.szRollbackLine({ latest: '2026.12.12', rolled_back_to: '2026.12.6', last_error: null });
assert.ok(noReason.includes('no reason'), 'a missing reason is admitted: ' + noReason);

// 5. The old line that printed the raw code is gone.
assert.equal(/updater: \$\{up\.last_result\}/.test(popup), false, 'the raw code path is gone');
assert.ok(/else if \(up\.last_result === 'rolled_back'\) parts\.push\(szRollbackLine\(up\)\)/.test(popup),
  'the rolled-back case goes through the readable line');

console.log('updater panel words: all checks passed');
