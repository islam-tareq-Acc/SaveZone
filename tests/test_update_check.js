// The update notice: one GitHub request a day at most, and a check that
// never runs twice when it does not have to.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = require('./paths').extension;
const source = fs.readFileSync(path.join(root, 'update_check.js'), 'utf8');

let pass = 0;
function ok(cond, name) {
  if (cond) { pass++; } else { console.log('FAIL:', name); process.exitCode = 1; }
}

const sandbox = { console };
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'update_check.js' });

const API = 'https://api.github.com/repos/AbdelrhmanUZaki/SaveZone/releases/latest';

function release(tag) {
  return { tag_name: tag, html_url: 'https://example/rel/' + tag };
}

(async () => {
  // 1. A newer release is reported, with the version the popup prints.
  {
    const calls = [];
    const notice = await sandbox.checkExtensionUpdate({
      fetchImpl: async (url, options) => {
        calls.push({ url, options });
        return { ok: true, json: async () => release('v1.2.0') };
      },
      currentVersion: '1.1.0',
      now: 0,
    });
    ok(notice.updateAvailable === true, 'a newer release is an update');
    ok(notice.latest === '1.2.0', 'the leading v is stripped');
    ok(notice.url === 'https://example/rel/v1.2.0', 'the release page is carried');
    ok(notice.checkedAt === 0, 'the check time is carried');
    ok(calls.length === 1 && calls[0].url === API, 'it reads the releases API once');
    ok(/application\/vnd\.github\+json/.test(calls[0].options.headers.Accept),
       'it asks for the GitHub JSON media type');
  }

  // 2. The same version, and an older one, are not updates.
  {
    const same = await sandbox.checkExtensionUpdate({
      fetchImpl: async () => ({ ok: true, json: async () => release('v1.1.0') }),
      currentVersion: '1.1.0',
      now: 1,
    });
    ok(same.updateAvailable === false, 'the same version is not an update');
  }
  {
    const older = await sandbox.checkExtensionUpdate({
      fetchImpl: async () => ({ ok: true, json: async () => release('v1.0.9') }),
      currentVersion: '1.1.0',
      now: 1,
    });
    ok(older.updateAvailable === false, 'an older release is not an update');
  }

  // 3. A failed request is an error the caller can swallow, not a fake notice.
  {
    let threw = false;
    try {
      await sandbox.checkExtensionUpdate({
        fetchImpl: async () => ({ ok: false, status: 500, json: async () => ({}) }),
        currentVersion: '1.1.0',
        now: 1,
      });
    } catch (e) {
      threw = true;
    }
    ok(threw, 'a failed request throws instead of inventing an update');
  }

  // 4. The once-a-day gate: fresh means no request.
  {
    const now = 24 * 60 * 60 * 1000;
    ok(sandbox.shouldCheckForUpdate(null, now) === true, 'nothing stored means check');
    ok(sandbox.shouldCheckForUpdate({ checkedAt: now - 1000 }, now) === false,
       'a check from a moment ago means wait');
    ok(sandbox.shouldCheckForUpdate({ checkedAt: now - 24 * 60 * 60 * 1000 }, now) === true,
       'a check from a day ago means check again');
  }

  // 5. The copy has the version and the three install paths.
  {
    const copy = sandbox.formatUpdateNotice({ updateAvailable: true, latest: '1.2.0' });
    ok(/1\.2\.0/.test(copy.summary), 'the summary names the new version');
    ok(copy.steps.length === 3, 'three install paths');
    ok(/git pull/.test(copy.steps[0]), 'the first path is the git install');
    ok(/ZIP/i.test(copy.steps[1]), 'the second path is the ZIP install');
    ok(/Chrome Web Store/i.test(copy.steps[2]), 'the third path is the store');

    const arabic = sandbox.formatUpdateNotice(
      { updateAvailable: true, latest: '1.2.0' },
      (key) => 'AR:' + key
    );
    ok(copy.summary !== arabic.summary, 'a translator changes the copy');
    ok(/AR:update_step_git/.test(arabic.steps[0]), 'the translator feeds the steps too');
  }

  // 6. The popup shows the notice, and both languages have the copy.
  {
    const popupHtml = fs.readFileSync(path.join(root, 'popup.html'), 'utf8');
    const popupJs = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');
    const i18nSrc = fs.readFileSync(path.join(root, 'i18n.js'), 'utf8');
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'));
    ok(manifest.version === '1.2.0', 'the manifest version is 1.2.0');
    ok(/id="updateNotice"/.test(popupHtml), 'the popup has a place for the notice');
    ok(/update_check\.js/.test(popupHtml), 'the popup loads the formatter');
    ok(/GET_UPDATE_NOTICE/.test(popupJs), 'the popup asks the worker for the notice');
    ok(/formatUpdateNotice/.test(popupJs), 'the popup formats the notice');

    const i18nSandbox = { window: {} };
    i18nSandbox.window = i18nSandbox;
    vm.createContext(i18nSandbox);
    vm.runInContext(i18nSrc, i18nSandbox, { filename: 'i18n.js' });
    const { STR, AR } = i18nSandbox.SZ_I18N;
    ['update_available', 'update_step_git', 'update_step_zip', 'update_step_store'].forEach((key) => {
      ok(!!STR[key] && !!AR[key] && STR[key] !== AR[key], `${key} is translated`);
    });
  }

  if (process.exitCode) console.log('FAILED');
  else console.log(`ok ${pass} checks`);
})();
