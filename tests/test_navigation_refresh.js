// Switching video, retrying after a failure, and the refresh button.
//
// He reported three things that are really one: a video that fails once could
// not be opened again, the refresh button only redrew the player, and a
// failure in one tab showed up in another. These assertions pin the fixes.
const fs = require('fs');
const path = require('path');

const root = require('./paths').extension;
const content = fs.readFileSync(path.join(root, 'content.js'), 'utf8');
const popup = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');
const popupHtml = fs.readFileSync(path.join(root, 'popup.html'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

// 1. A video that failed once can be tried again.
ok(/function refreshCurrentVideo\(/.test(content), 'refreshCurrentVideo exists');
ok(/async function refreshCurrentVideo\(reason = 'manual'\)[\s\S]{0,2000}loadingVideoId = null;/.test(content),
   'refresh clears a stale loadingVideoId');
ok(/async function refreshCurrentVideo\(reason = 'manual'\)[\s\S]{0,2000}currentAudioInfo = null;/.test(content),
   'refresh drops the cached audio info');
ok(/async function refreshCurrentVideo\(reason = 'manual'\)[\s\S]{0,2400}freshResolveRequested = true;/.test(content),
   'refresh asks the engine for a fresh resolve');
ok(/async function refreshCurrentVideo\(reason = 'manual'\)[\s\S]{0,2600}processCurrentVideo\(true, videoId\)/.test(content),
   'refresh re-runs the load for the current video');

// 2. The refresh request is distinguishable from a cached one.
ok(/if \(freshResolveRequested\) \{[\s\S]{0,400}params\.push\('refresh=1'\)/.test(content),
   'the stream request carries refresh=1 after a refresh');

// 3. Navigation retries instead of refusing a video whose earlier attempt ended.
ok(/if \(newVideoId === loadingVideoId\) \{[\s\S]{0,600}SESSION_STREAM_STATE\.IN_FLIGHT/.test(content),
   'navigation only defers while a request is genuinely in flight');
ok(/retrying \$\{newVideoId\}: loadingVideoId was stale/.test(content),
   'a stale loadingVideoId is cleared and retried');

// 4. The refresh button does the real thing, not a redraw.
ok(/refreshCurrentVideo\('manual-refresh'\)/.test(content), 'the player refresh button re-resolves');
ok(!/Same video already loaded: redraw the player state only/.test(content),
   'the old redraw-only path is gone');

// 5. The popup refresh drops the cached format list and asks the page to redo it.
ok(/async function clearFormatsCacheFor\(videoId\)/.test(popup), 'popup can clear a video format cache');
ok(/szSendToTab\(tab, \{ type: 'REFRESH_VIDEO' \}\)/.test(popup),
   'popup refresh asks the page to re-resolve');
ok(/message\.type === 'REFRESH_VIDEO'/.test(content), 'the page answers REFRESH_VIDEO');

// 6. Diagnostics: what the engine is actually working with, and on which video.
ok(/id="diagnosticsBtn"/.test(popupHtml), 'there is a diagnostics button');
ok(/id="diagnosticsPanel"/.test(popupHtml) && /id="diagnosticsBody"/.test(popupHtml),
   'there is a diagnostics panel with a body');
ok(/apiFetch\('\/diagnostics'/.test(popup), 'the panel reads /diagnostics');
ok(/Video in this tab: \$\{diagnosticsVideoId\(\)\}/.test(popup),
   'the panel names the video it is working on');
ok(/JavaScript runtime: \$\{szRuntimeLine\(js\)\}/.test(popup), 'the panel shows the JavaScript runtime');
ok(/Clients tried in order:/.test(popup), 'the panel shows the clients that were tried');
ok(/Last failure: \$\{fail\.code\} on \$\{fail\.video_id\}/.test(popup),
   'the panel shows the last failure and its video');

// 7. Cross-tab: the format cache stays keyed by video id, never by "current".
ok(/yt_formats_\$\{FORMATS_CACHE_VERSION\}_\$\{videoId\}/.test(popup),
   'the format cache key still includes the video id');
ok(/k\.endsWith\(`_\$\{videoId\}`\)/.test(popup),
   'clearing the cache only touches that video');

// 8. A refresh always reaches the engine, even when the in-memory switch is
//    stale: the button re-reads storage and processCurrentVideo re-checks
//    before it refuses.
ok(/isEnabled = true;[\s\S]{0,200}sessionStorage\.setItem\('ytap_enabled', 'true'\)/.test(content),
   'refresh turns audio on for this tab and remembers it');
ok(/if \(!isEnabled\) \{[\s\S]{0,600}stillDisabled/.test(content),
   'a stale disabled flag is re-checked against storage before refusing');

// 9. The Diagnostics panel never prints an object, and it says what state the
//    runtime is in instead of a bare "none found".
ok(/function szFormatSite\(site\)/.test(popup), 'sites are formatted, not stringified');
ok(/site\.site \|\| site\.name \|\| site\.domain/.test(popup), 'a site object is read by its name');
ok(/function szFormatList\(list\)/.test(popup), 'lists go through the formatter');
ok(/szFormatList\(d\.cookies\.sites\)/.test(popup), 'the cookie line uses the formatter');
ok(!/\(d\.cookies\.sites \|\| \[\]\)\.join/.test(popup), 'the cookie line no longer joins raw objects');
ok(/function szRuntimeLine\(js\)/.test(popup), 'the runtime line has its own renderer');
ok(/downloading Deno now/.test(popup), 'a download in progress is named');
ok(/not available: \$\{dl\.detail/.test(popup), 'a failed download shows its reason');
ok(/downloaded but not usable/.test(popup), 'a runtime that will not run is named');
ok(/function szYtdlpLine\(d\)/.test(popup), 'the yt-dlp line has its own renderer');
ok(/latest on PyPI/.test(popup), 'the yt-dlp line names the latest release when there is one');

if (!process.exitCode) {
  console.log(`PASS: ${pass} assertions`);
}
