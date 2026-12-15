/* SaveZone - extension update notice.
 *
 * Loaded by the popup and by the background service worker (dynamic import).
 * It reads the latest GitHub release once a day, compares it with this
 * extension's version, and formats the short "how to update" copy. It makes
 * one request and stores nothing itself: the caller owns storage and timing.
 */
(function (root) {
  'use strict';

  const API_URL = 'https://api.github.com/repos/AbdelrhmanUZaki/SaveZone/releases/latest';
  const RELEASES_URL = 'https://github.com/AbdelrhmanUZaki/SaveZone/releases/latest';
  const CHECK_INTERVAL_MS = 24 * 60 * 60 * 1000;

  // Plain English defaults: the popup passes szT() for the chosen language.
  const COPY = {
    update_available: 'SaveZone {version} is available',
    update_step_git: 'Git install: run "git pull", then reload SaveZone on chrome://extensions.',
    update_step_zip: 'ZIP install: download the latest release, replace the folder, then reload SaveZone on chrome://extensions.',
    update_step_store: 'Chrome Web Store install: the update installs by itself.',
  };

  // "v2026.12.6" -> [2026, 12, 6]; anything else -> null.
  function parseVersion(text) {
    const parts = String(text || '').trim().replace(/^v/i, '').split('.');
    if (!parts.length || parts.length > 3) return null;
    const numbers = [];
    for (const part of parts) {
      if (!/^\d+$/.test(part)) return null;
      numbers.push(Number(part));
    }
    return numbers;
  }

  function isNewer(candidate, current) {
    const a = parseVersion(candidate);
    const b = parseVersion(current);
    if (!a || !b) return false;
    for (let i = 0; i < Math.max(a.length, b.length); i++) {
      const left = a[i] || 0;
      const right = b[i] || 0;
      if (left !== right) return left > right;
    }
    return false;
  }

  function shouldCheckForUpdate(stored, now) {
    if (!stored || typeof stored.checkedAt !== 'number') return true;
    return (now - stored.checkedAt) >= CHECK_INTERVAL_MS;
  }

  async function checkExtensionUpdate(options) {
    const settings = options || {};
    const now = typeof settings.now === 'number' ? settings.now : Date.now();
    const fetchImpl = settings.fetchImpl || root.fetch;
    const currentVersion = settings.currentVersion || '';
    const response = await fetchImpl(API_URL, {
      headers: { Accept: 'application/vnd.github+json' },
      cache: 'no-store',
    });
    if (!response.ok) {
      throw new Error(`GitHub answered ${response.status || 'nothing'}`);
    }
    const release = await response.json();
    const latest = String((release && release.tag_name) || '').trim().replace(/^v/i, '');
    if (!latest) {
      throw new Error('The release had no tag name');
    }
    return {
      updateAvailable: isNewer(latest, currentVersion),
      latest,
      current: currentVersion,
      url: (release && release.html_url) || RELEASES_URL,
      checkedAt: now,
    };
  }

  function formatUpdateNotice(notice, translate) {
    const say = typeof translate === 'function'
      ? (key) => translate(key)
      : (key) => COPY[key];
    const version = String((notice && notice.latest) || '');
    return {
      summary: say('update_available').replace('{version}', version),
      steps: [
        say('update_step_git'),
        say('update_step_zip'),
        say('update_step_store'),
      ],
    };
  }

  root.checkExtensionUpdate = checkExtensionUpdate;
  root.shouldCheckForUpdate = shouldCheckForUpdate;
  root.formatUpdateNotice = formatUpdateNotice;
})(typeof globalThis !== 'undefined' ? globalThis : this);
