// The cookie permission is asked per site, at the click, and never for all
// sites. The session is refreshed only when the engine says it is stale.
const fs = require('fs');
const path = require('path');

const root = require('./paths').extension;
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
ok(fixedHosts.every((h) => /youtube|googlevideo|127\.0\.0\.1|localhost|api\.github\.com/.test(h)),
   'the granted host permissions are YouTube, the local engine and the release check');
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
ok(/fetchAndRenderLinkFormats\(url, useCookies\);\s*\n\s*\}/.test(fetchBlock), 'the fetch still runs after a refusal');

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

// 6. A refusal is not just a message: that link is fetched and downloaded
//    with no cookies at all, so a saved session for the site is never used
//    behind the user's back.
ok(/let useCookies = true;/.test(fetchBlock), 'the fetch starts out allowed to use cookies');
ok(/useCookies = false;/.test(fetchBlock), 'a refusal turns cookies off for this link');
ok(/fetchAndRenderLinkFormats\(url, useCookies\)/.test(fetchBlock), 'the decision is passed to the fetch');
ok(/linkModeUseCookies = useCookies !== false;/.test(popup), 'link mode remembers the decision');
ok(/\/link\/formats\?url=\$\{encodeURIComponent\(url\)\}&cookies=\$\{useCookies === false \? 0 : 1\}/.test(popup),
   'the format listing carries the cookie decision to the engine');
ok(/cookies: linkModeUseCookies \? 1 : 0,/.test(popup), 'the download carries it too');
ok(/else linkModeUseCookies = false;/.test(popup),
   'a permission missing at download time also turns cookies off');

const background = fs.readFileSync(path.join(root, 'background.js'), 'utf8');
ok(/params\.set\('cookies', cookies === 0 \|\| cookies === false \? '0' : '1'\)/.test(background),
   'the background passes the decision to the engine');

// 7. The words match the behaviour.
const i18n = fs.readFileSync(path.join(root, 'i18n.js'), 'utf8');
const refusalLine = (i18n.match(/cookies_need_permission: '([^']*)'/) || [])[1] || '';
ok(/no cookies at all/.test(refusalLine), 'the refusal text says no cookies are used at all');
ok(/saved session is not used/.test(refusalLine), 'and that the saved session is not used for it');

// 8. The session status names its site instead of assuming YouTube.
ok(/session_ok: 'Session in use: \{n\} cookies from \{site\}\./.test(i18n),
   'the session status names the site');
ok(/session_in_use: 'Session in use: \{n\} cookies from \{site\}\./.test(i18n),
   'the panel has a per-site line');
const anonymousLine = (i18n.match(/session_anonymous: '([^']*)'/) || [])[1] || '';
ok(/\{site\}/.test(anonymousLine) && !/YouTube/.test(anonymousLine),
   'the not-signed-in line names the site and never says YouTube');
ok(/refreshSessionStatus/.test(popup), 'the panel asks the engine which sites the session holds');
ok(/data\.session_sites/.test(popup), 'and lists the sites the file really holds');

// 9. The YouTube sign-in button only appears next to a YouTube session.
ok(/isYouTubeSite = \/\(\^\|\\\.\)youtube/.test(popup), 'the sign-in button is gated on the site being YouTube');
ok(/signinBtn\.style\.display = isYouTubeSite \? '' : 'none'/.test(popup),
   'a session for another site does not offer the YouTube sign-in button');
ok(/hasYouTube = sites\.some/.test(popup), 'the panel checks the sites the file holds before offering it');

// 10. A site that wants a session says so in its own name, not YouTube's.
ok(/function translateLinkError\(code, host\)/.test(popup), 'the link path has its own error mapping');
ok(/key === 'SIGN_IN_REQUIRED' \|\| key === 'SESSION_EXPIRED'/.test(popup),
   'a session-required answer is recognised');
ok(/translateLinkError\(err\.detail, linkHost\)/.test(popup), 'the link fetch uses it with the pasted host');
const siteSignIn = (i18n.match(/err_sign_in_site: '([^']*)'/) || [])[1] || '';
ok(/\{site\}/.test(siteSignIn) && !/YouTube/.test(siteSignIn),
   'the sentence names the site and never says YouTube');

console.log(`cookie permission and refresh: ${pass} checks passed`);
