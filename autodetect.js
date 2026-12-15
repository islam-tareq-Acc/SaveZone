/* SaveZone - the popup's per-site auto-detect switch (#21).
 *
 * Turning it on asks for that one origin and then tells the worker to
 * register the detector. Turning it off only tells the worker. A refusal
 * leaves the switch off and registers nothing.
 */
(function (root) {
  'use strict';

  function normalizeOrigin(value) {
    try {
      const url = new URL(String(value || ''));
      if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
      return url.origin;
    } catch (e) {
      return null;
    }
  }

  async function toggle(origin, wanted, chromeApi) {
    const api = chromeApi || root.chrome;
    const clean = normalizeOrigin(origin);
    if (!clean) return { ok: false, reason: 'bad_origin' };
    if (wanted) {
      let granted = false;
      try {
        granted = await api.permissions.request({ origins: [clean + '/*'] });
      } catch (e) {
        granted = false;
      }
      if (!granted) return { ok: false, reason: 'denied' };
      const result = await api.runtime.sendMessage({ type: 'ENABLE_AUTODETECT', origin: clean });
      return {
        ok: !!(result && result.ok),
        origins: (result && result.origins) || [],
      };
    }
    const result = await api.runtime.sendMessage({ type: 'DISABLE_AUTODETECT', origin: clean });
    return {
      ok: !!(result && result.ok),
      origins: (result && result.origins) || [],
    };
  }

  root.SaveZoneAutoDetect = { normalizeOrigin, toggle };
})(typeof globalThis !== 'undefined' ? globalThis : this);
