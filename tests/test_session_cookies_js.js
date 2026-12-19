// session_cookies.js: the extension reads cookies through chrome.cookies and
// hands them to the engine. No database, no exported file.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');

const source = fs.readFileSync(path.join(__dirname, '..', 'src', 'extension', 'session_cookies.js'), 'utf8');
const sandbox = { console, module: { exports: {} } };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'session_cookies.js' });

const collect = sandbox.savezoneCollectSessionCookies;
const signedIn = sandbox.savezoneLooksSignedIn;

function fakeCookieApi(cookies, calls) {
  return {
    getAll: (details) => {
      calls.push(details);
      return Promise.resolve(cookies);
    },
  };
}

(async () => {
  // 1. What chrome.cookies returns becomes the payload the engine writes.
  {
    const calls = [];
    const api = fakeCookieApi([
      { name: 'SID', value: 'abc', domain: '.youtube.com', path: '/', secure: true, httpOnly: true, hostOnly: false, expirationDate: 4102444800 },
      { name: 'PREF', value: 'tz=Africa.Cairo', domain: '.youtube.com', path: '/', secure: true, httpOnly: false, hostOnly: false },
    ], calls);
    const out = await collect(api, 'youtube.com');
    assert.equal(calls.length, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), { domain: 'youtube.com' });
    assert.equal(out.length, 2);
    assert.deepEqual(JSON.parse(JSON.stringify(out[0])), {
      name: 'SID', value: 'abc', domain: '.youtube.com', path: '/',
      secure: true, httpOnly: true, hostOnly: false,
      expirationDate: 4102444800, sameSite: null,
    });
    assert.equal(out[1].expirationDate, null, 'a session cookie carries no expiry');
  }

  // 2. A leading dot in the site name is not passed through to the API.
  {
    const calls = [];
    await collect(fakeCookieApi([], calls), '.youtube.com');
    assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), { domain: 'youtube.com' });
  }

  // 3. Signed in means one of the account cookies is present.
  {
    assert.equal(signedIn([{ name: 'SID' }]), true);
    assert.equal(signedIn([{ name: '__Secure-3PSID' }]), true);
    assert.equal(signedIn([{ name: 'PREF' }, { name: 'VISITOR_INFO1_LIVE' }]), false);
    assert.equal(signedIn([]), false);
  }

  // 4. Junk is dropped instead of being sent to the engine.
  {
    const api = fakeCookieApi([
      { name: '', value: 'x', domain: '.youtube.com' },
      { name: 'NODOMAIN', value: 'x' },
      { name: 'OK', value: '1', domain: '.youtube.com', path: '/' },
    ], []);
    const out = await collect(api, 'youtube.com');
    assert.deepEqual(Array.from(out, (c) => c.name), ['OK']);
  }

  // 5. The same cookie twice is only sent once.
  {
    const cookie = { name: 'SID', value: 'a', domain: '.youtube.com', path: '/', hostOnly: false };
    const out = await collect(fakeCookieApi([cookie, { ...cookie }], []), 'youtube.com');
    assert.equal(out.length, 1);
  }

  // 6. No cookie API, no crash: an empty list and the popup says so.
  {
    assert.equal((await collect(null, 'youtube.com')).length, 0);
    assert.equal((await collect({}, 'youtube.com')).length, 0);
    assert.equal((await collect(fakeCookieApi([], []), '')).length, 0);
  }

  console.log('test_session_cookies_js.js: all checks passed');
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
