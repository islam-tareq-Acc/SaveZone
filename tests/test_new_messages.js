// Every failure code the engine can return has a sentence in both languages,
// and the popup has a case for it. A code with no sentence is a blank toast.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');

const root = require('./paths').extension;
const i18nSrc = fs.readFileSync(path.join(root, 'i18n.js'), 'utf8');
const popupSrc = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');

const sandbox = { window: {} };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(i18nSrc, sandbox, { filename: 'i18n.js' });
const { STR, AR } = sandbox.SZ_I18N;

const CODES = [
  ['SIGN_IN_REQUIRED', 'err_sign_in'],
  ['SESSION_EXPIRED', 'err_session_expired'],
  ['DRM_PROTECTED', 'err_drm'],
  ['AGE_RESTRICTED', 'err_age_restricted'],
  ['LIVE_STREAM', 'err_live_stream'],
  ['NO_MEDIA', 'err_no_media'],
  ['PRIVATE_PLAYLIST', 'err_private_playlist'],
  ['NO_FFMPEG', 'err_no_ffmpeg'],
  ['RATE_LIMITED', 'err_rate_limited'],
  ['PAGE_STALE', 'err_page_stale'],
  ['UNKNOWN_ERROR', 'err_unknown'],
];

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

CODES.forEach(([code, key]) => {
  ok(typeof STR[key] === 'string' && STR[key].length > 10, `${key} exists in English`);
  ok(typeof AR[key] === 'string' && AR[key].length > 10, `${key} exists in Arabic`);
  ok(STR[key] !== AR[key], `${key} is actually translated`);
  ok(popupSrc.includes(`case '${code}':`), `popup has a case for ${code}`);
});

// The new batch strings must exist too: they are rendered straight into the card.
['batch_pace_note', 'batch_skipped', 'batch_failed', 'mix_capped', 'eta_left',
 'already_queued', 'copy_details'].forEach((key) => {
  ok(typeof STR[key] === 'string' && STR[key].length > 1, `${key} exists in English`);
  ok(typeof AR[key] === 'string' && AR[key].length > 1, `${key} exists in Arabic`);
});

// A placeholder that the caller does not fill would reach the user literally.
['mix_capped'].forEach((key) => {
  ok(STR[key].includes('{n}') && AR[key].includes('{n}'), `${key} keeps its {n} placeholder`);
  ok(popupSrc.includes(`szT('${key}').replace('{n}'`), `${key} is filled in the popup`);
});
ok(popupSrc.includes("szT('eta_left').replace('{time}'"), 'eta_left is filled in the popup');

console.log(`new messages: ${pass} checks passed`);
