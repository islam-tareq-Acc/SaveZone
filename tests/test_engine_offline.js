// Engine offline is one state with one sentence and one action, and no
// request path ever reaches the words the user reads.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = require('./paths').extension;
const popupSrc = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');
const htmlSrc = fs.readFileSync(path.join(root, 'popup.html'), 'utf8');
const i18nSrc = fs.readFileSync(path.join(root, 'i18n.js'), 'utf8');

const sandbox = { window: {} };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(i18nSrc, sandbox, { filename: 'i18n.js' });
const { STR, AR } = sandbox.SZ_I18N;

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

// 1. The sentence names the script he has to run, in both languages.
['engine_offline_action', 'engine_start_failed'].forEach((key) => {
  ok(/START_SaveZone\.cmd/.test(STR[key]), `${key} names START_SaveZone.cmd in English`);
  ok(/START_SaveZone\.cmd/.test(AR[key]), `${key} names START_SaveZone.cmd in Arabic`);
});
['engine_offline_action_unix', 'engine_start_failed_unix'].forEach((key) => {
  ok(/run_engine\.sh/.test(STR[key]), `${key} names run_engine.sh in English`);
  ok(/run_engine\.sh/.test(AR[key]), `${key} names run_engine.sh in Arabic`);
});
ok(STR.engine_offline_action !== AR.engine_offline_action, 'the offline sentence is translated');
ok(STR.engine_offline_action_unix !== AR.engine_offline_action_unix,
   'the POSIX offline sentence is translated');
ok(STR.engine_start_btn !== AR.engine_start_btn, 'the start button is translated');
ok(STR.engine_slow !== AR.engine_slow, 'the slow-engine sentence is translated');

// 2. No user-visible string carries a URL or a request path.
Object.keys(STR).forEach((key) => {
  ok(!/https?:\/\//.test(STR[key]), `${key} has no URL in English`);
});
['engine_unreachable', 'engine_reach_failed', 'engine_offline_action'].forEach((key) => {
  ok(!/is it running\?/i.test(STR[key]), `${key} does not ask a question instead of telling the fix`);
});

// 3. The old timeout message with a path in it is gone, and the two panels that
// printed err.message now print the friendly one.
ok(!popupSrc.includes('did not answer in time'), 'the "did not answer in time (/path)" message is gone');
ok(popupSrc.includes('function friendlyError('), 'friendlyError exists');
const friendlySites = popupSrc.match(/downloadError\.textContent = friendlyError\(/g) || [];
ok(friendlySites.length === 2, 'both format panels use friendlyError');
ok(!/downloadError\.textContent = err\.message/.test(popupSrc),
   'no panel prints the raw error message');

// 4. A timeout asks the engine which failure it is.
ok(popupSrc.includes('async function engineAnswers('), 'engineAnswers probes /ping');
ok(popupSrc.includes('engineSlowError(path) : engineOfflineError(path)'),
   'a timeout becomes offline or slow, decided by the probe');

// 5. The bar is real and wired.
ok(htmlSrc.includes('id="engineOfflineBar"'), 'the offline bar exists in the popup');
ok(htmlSrc.includes('id="engineStartBtn"'), 'the start button exists');
ok(htmlSrc.includes('id="engineSetupLink"'), 'the "where is it" button exists');
ok(popupSrc.includes("type: 'ENSURE_ENGINE'"), 'the start button asks the native host to start the engine');
ok(popupSrc.includes("getElementById('engineOfflineBar')"), 'connectivity state drives the bar');
ok(popupSrc.includes('showEngineStartFailure'), 'a failed start explains what to run by hand');

// 6. The other two surfaces that talk to the engine say the same thing.
const advancedSrc = fs.readFileSync(path.join(root, 'advanced.js'), 'utf8');
const contentSrc = fs.readFileSync(path.join(root, 'content.js'), 'utf8');
ok(/engine_offline_action/.test(advancedSrc), 'the advanced page names the offline state');
ok(/engine_offline_action_unix/.test(advancedSrc), 'the advanced page picks the POSIX text too');
ok(/failed to fetch|networkerror/i.test(advancedSrc), 'the advanced page detects a dead engine');
ok(/START_SaveZone\.cmd/.test(contentSrc), 'the in-page overlay names the script to run');
ok(/run_engine\.sh/.test(contentSrc), 'the in-page overlay also names run_engine.sh');
ok(!/Make sure the local engine is running/.test(contentSrc), 'the vague "make sure it is running" hint is gone');

// 7. The pick is by platform, not guessed.
ok(/navigator\.platform/.test(popupSrc), 'the popup reads the platform');
ok(/engine_offline_action_unix/.test(popupSrc) && /engine_start_failed_unix/.test(popupSrc),
   'the popup has a POSIX branch for both messages');
ok(/navigator\.platform/.test(contentSrc), 'the in-page overlay reads the platform');
ok(/navigator\.platform/.test(advancedSrc), 'the advanced page reads the platform');

console.log(`engine offline: ${pass} checks passed`);
