// Every message to a tab goes through one helper, and its lastError is read.
//
// The red line he saw on popup.html, "Unchecked runtime.lastError: Could not
// establish connection. Receiving end does not exist.", came from a
// chrome.tabs.sendMessage callback that never looked at
// chrome.runtime.lastError. Chrome logs that for every such call, so the only
// fix is to read it every time, and to stop messaging tabs we never inject
// into.
const fs = require('fs');
const path = require('path');

const root = require('./paths').extension;
const popup = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');
const background = fs.readFileSync(path.join(root, 'background.js'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

// 1. There is exactly one place that messages a tab, and it reads the error.
const sendCalls = popup.match(/chrome\.tabs\.sendMessage\(/g) || [];
ok(sendCalls.length === 1, `only the helper calls chrome.tabs.sendMessage (found ${sendCalls.length})`);
ok(/function szSendToTab\(/.test(popup), 'szSendToTab exists');
ok(/const err = chrome\.runtime\.lastError;/.test(popup), 'the helper reads chrome.runtime.lastError');

// 2. A missing receiver is a typed result, not a throw.
ok(/reason: 'no_receiver'/.test(popup), 'a missing receiver returns no_receiver');
ok(/reason: 'unsupported_page'/.test(popup), 'a page we never inject into is refused up front');
ok(/reason: 'no_tab'/.test(popup), 'no tab is its own result');

// 3. A page we should be active on gets the script injected, once, then a retry.
ok(/function szEnsureContentScript\(/.test(popup), 'injection helper exists');
ok(/chrome\.scripting\.executeScript\(\{ target: \{ tabId: tab\.id \}, files: SZ_CONTENT_SCRIPTS \}\)/.test(popup),
   'the content scripts are injected programmatically');
ok(/const SZ_CONTENT_SCRIPTS = \['remote_audio\.js', 'player_support\.js', 'content\.js'\]/.test(popup),
   'the same three scripts the manifest loads are injected');
ok(/deliver\(false\)/.test(popup), 'the message is retried once after injection');

// 4. Pages we must never message are refused without asking the browser.
ok(/chromewebstore/.test(popup), 'the Web Store is excluded');
ok(/if \(!\/\^https\?:/.test(popup), 'only http(s) pages are considered');

// 5. Per-tab record of injection state.
ok(/const szTabInjectionState = new Map\(\)/.test(popup), 'injection state is kept per tab');

// 6. No callback in either file leaves lastError unread.
function uncheckedSendMessage(source, name) {
  // Only a real callback argument counts: sendMessage(a, b, (response) => {...}).
  // A promise .catch(() => {}) is not a callback for this rule.
  const pattern = /chrome\.tabs\.sendMessage\([^;]*?,\s*\((\w*)\)\s*=>\s*\{([\s\S]{0,400}?)\}\s*\)/g;
  let match;
  let bad = 0;
  while ((match = pattern.exec(source))) {
    if (!/lastError/.test(match[2])) bad++;
  }
  ok(bad === 0, `${name}: every sendMessage callback reads lastError (${bad} do not)`);
}
uncheckedSendMessage(popup, 'popup');
uncheckedSendMessage(background, 'background');

// 7. The popup's own flows use the helper, not the raw API.
ok(/szSendToTab\(\{ id: tabId \}, \{ type: 'GET_PAGE_URL' \}\)/.test(popup), 'GET_PAGE_URL goes through the helper');
ok(/szSendToTab\(activeTab, \{ type: 'GET_STATUS' \}\)/.test(popup), 'GET_STATUS goes through the helper');
ok(/await szSendToTab\(tab, \{ type: 'REFRESH_VIDEO' \}\)/.test(popup), 'REFRESH_VIDEO goes through the helper');
ok(/await szSendToTab\(tab, msg\)/.test(popup), 'player commands go through the helper');

if (!process.exitCode) {
  console.log(`PASS: ${pass} assertions`);
}
