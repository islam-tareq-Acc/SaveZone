// The cookie permission is asked per site, at the click, and never for all
// sites. The session is refreshed only when the engine says it is stale.
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'));
const popup = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

// 1. No all_urls anywhere, and the cookie permission is declared honestly.
const manifestText = JSON.stringify(manifest);
ok(!/all_urls/.test(manifestText), 'the manifest never asks for all_urls');
ok((manifest.permissions || []).includes('cookies'), 'the cookies permission is declared');
ok(Array.isArray(manifest.optional_host_permissions), 'optional host permissions exist');

const fixedHosts = manifest.host_permissions || [];
ok(fixedHosts.every((h) => /youtube|googlevideo|127\.0\.0\.1|localhost/.test(h)),
   'the granted host permissions are YouTube and the local engine only');
ok(!fixedHosts.some((h) => h === '*://*/*' || h === '<all_urls>'), 'no all-sites host is granted up front');
ok(fixedHosts.every((h) => h !== '*://*/*'), 'every granted host is scoped to a site');

// 2. The request is for one origin, built from the host the user pasted.
ok(/async function ensureSitePermission\(host\)/.test(popup), 'ensureSitePermission exists');
ok(/chrome\.permissions\.request\(\{ origins: \[origin\] \}\)/.test(popup),
   'the request names one origin, not a wildcard');
ok(/const origin = `https:\/\/(\$\{clean\}|\$\{host\})\/\*`/.test(popup), 'the origin is built from the host');
ok(/youtube\\\.com\$/.test(popup), 'YouTube is recognised and skipped, since it is already granted');

// 3. It is asked on the Fetch click, while the gesture is live, and a refusal
//    does not stop the download.
ok(/async function startLinkFetch\(\)/.test(popup), 'the fetch handler is async so it can await the prompt');
const fetchBlock = popup.slice(popup.indexOf('async function startLinkFetch()'), popup.indexOf('async function fetchAndRenderFormats()'));
ok(/await ensureSitePermission\(host\)/.test(fetchBlock), 'the permission is asked inside the click');
ok(/cookies_need_permission/.test(fetchBlock), 'a refusal is explained');
ok(/fetchAndRenderLinkFormats\(url\);\s*\n\s*\}/.test(fetchBlock), 'the fetch still runs after a refusal');

// 4. The prompt happens once, at the fetch click; the download path only
//    uses what was granted.
const permissionUses = (popup.match(/ensureSitePermission\(/g) || []).length;
ok(permissionUses === 2, 'ensureSitePermission is defined once and called from one place');
ok((popup.match(/chrome\.permissions\.contains/g) || []).length >= 2,
   'the download path checks what was granted instead of asking again');

// 5. Refresh only when the engine says the cookies are stale.
ok(/async function sessionNeedsRefresh\(\)/.test(popup), 'sessionNeedsRefresh exists');
ok(/session_stale === true/.test(popup), 'it reads the engine\'s staleness flag');
ok(/if \(await sessionNeedsRefresh\(\)\) syncBrowserSession/.test(popup),
   'the popup-open refresh is gated by it');
ok(/sessionSyncEnabled && await sessionNeedsRefresh\(\)/.test(popup),
   'the batch refresh is gated by it');

console.log(`cookie permission and refresh: ${pass} checks passed`);
