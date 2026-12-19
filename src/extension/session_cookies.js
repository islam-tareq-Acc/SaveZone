/* SaveZone session cookies: read them from the browser, hand them to the engine.
 *
 * Why this exists: yt-dlp can read a browser's cookie database, but newer
 * Chrome and Edge encrypt it with app-bound encryption, and the copy fails
 * while the browser is running. The extension does not have that problem: it
 * can ask chrome.cookies for the cookies of a site directly, no database and no
 * exported file. Those cookies are posted to the local engine, which writes the
 * Netscape file yt-dlp understands into its own private folder.
 *
 * Nothing here talks to the network except the local engine, and no cookie is
 * ever stored in extension storage.
 */
(function (root) {
  'use strict';

  // Cookies that only exist when a YouTube account is signed in.
  var AUTH_COOKIES = [
    'SID', 'HSID', 'SSID', 'APISID', 'SAPISID', 'LOGIN_INFO',
    '__Secure-1PSID', '__Secure-3PSID',
    '__Secure-1PAPISID', '__Secure-3PAPISID',
  ];

  function toPayload(cookie) {
    if (!cookie || !cookie.name || !cookie.domain) return null;
    return {
      name: String(cookie.name),
      value: cookie.value == null ? '' : String(cookie.value),
      domain: String(cookie.domain),
      path: cookie.path || '/',
      secure: !!cookie.secure,
      httpOnly: !!cookie.httpOnly,
      hostOnly: !!cookie.hostOnly,
      // A session cookie has no expiry; the engine writes 0 for those.
      expirationDate: cookie.expirationDate || null,
      sameSite: cookie.sameSite || null,
    };
  }

  /**
   * Every cookie this browser holds for a site, ready for the engine.
   * @param {{getAll: Function}} cookieApi chrome.cookies (or a fake in tests)
   * @param {string} site domain, such as youtube.com
   * @returns {Promise<object[]>}
   */
  async function collectSessionCookies(cookieApi, site) {
    if (!cookieApi || typeof cookieApi.getAll !== 'function') return [];
    var domain = String(site || '').replace(/^\./, '');
    if (!domain) return [];
    var raw = await cookieApi.getAll({ domain: domain });
    var out = [];
    var seen = {};
    (raw || []).forEach(function (cookie) {
      var payload = toPayload(cookie);
      if (!payload) return;
      var key = payload.domain + '|' + payload.path + '|' + payload.name;
      if (seen[key]) return;
      seen[key] = true;
      out.push(payload);
    });
    return out;
  }

  /**
   * Is this browser signed in to the site the cookies came from?
   * @param {object[]} cookies
   * @returns {boolean}
   */
  function looksSignedIn(cookies) {
    return (cookies || []).some(function (cookie) {
      return AUTH_COOKIES.indexOf(cookie && cookie.name) !== -1;
    });
  }

  root.savezoneCollectSessionCookies = collectSessionCookies;
  root.savezoneLooksSignedIn = looksSignedIn;
  root.savezoneAuthCookieNames = AUTH_COOKIES;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { collectSessionCookies: collectSessionCookies, looksSignedIn: looksSignedIn, AUTH_COOKIES: AUTH_COOKIES };
  }
}(typeof globalThis !== 'undefined' ? globalThis : this));
