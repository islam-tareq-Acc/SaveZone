// i18n: Arabic applies to a DOM snapshot of the real popup.html, English stays intact.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..');
const i18nSrc = fs.readFileSync(path.join(root, 'i18n.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'popup.html'), 'utf8');

// minimal DOM shim over the data-i18n attributes found in popup.html
function makeEl(attr, key) {
  return { attr, key, textContent: '', innerHTML: '', attrs: {}, getAttribute(a) { return a === attr ? key : null; }, setAttribute(a, v) { this.attrs[a] = v; } };
}
const i18nKeys = [...html.matchAll(/data-i18n="([^"]+)"/g)].map(m => m[1]);
const htmlKeys = [...html.matchAll(/data-i18n-html="([^"]+)"/g)].map(m => m[1]);
const phKeys = [...html.matchAll(/data-i18n-ph="([^"]+)"/g)].map(m => m[1]);
const titleKeys = [...html.matchAll(/data-i18n-title="([^"]+)"/g)].map(m => m[1]);

const els = [
  ...i18nKeys.map(k => makeEl('data-i18n', k)),
  ...htmlKeys.map(k => makeEl('data-i18n-html', k)),
  ...phKeys.map(k => makeEl('data-i18n-ph', k)),
  ...titleKeys.map(k => makeEl('data-i18n-title', k)),
];
const docEl = { lang: '', dir: '' };
const documentShim = {
  documentElement: docEl,
  querySelectorAll(sel) {
    const attr = sel.match(/\[(data-i18n[a-z-]*)\]/)[1];
    return els.filter(e => e.attr === attr);
  },
};
const sandbox = { window: {}, document: documentShim };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(i18nSrc, sandbox);

let pass = 0, fail = 0;
function ok(cond, name) { if (cond) { pass++; } else { fail++; console.log('FAIL:', name); } }

ok(i18nKeys.length >= 70, `popup.html carries >=70 data-i18n keys (got ${i18nKeys.length})`);

// Arabic apply
sandbox.szApplyLang('ar', documentShim);
ok(docEl.lang === 'ar' && docEl.dir === 'rtl', 'ar sets lang=ar dir=rtl');
const settings = els.find(e => e.key === 'settings');
ok(settings && settings.textContent === 'الإعدادات', 'settings translated to Arabic');
const runHtml = els.find(e => e.key === 'setup_run_html');
ok(runHtml && runHtml.innerHTML.includes('<b>SETUP_Windows.cmd</b>') && runHtml.innerHTML.includes('شغّل'), 'html variant keeps markup, translates text');
const linkPh = els.find(e => e.key === 'link_input_ph');
ok(linkPh && /[\u0600-\u06FF]/.test(linkPh.attrs.placeholder), 'placeholder translated');
ok(sandbox.szT('err_no_formats') === 'لا توجد صيغ قابلة للتحميل لهذا الرابط.', 'szT dynamic string in Arabic');

// every key used in popup.html has both translations
const allKeys = [...i18nKeys, ...htmlKeys, ...phKeys, ...titleKeys];
const missing = allKeys.filter(k => sandbox.SZ_I18N.tr('en', k) === null || sandbox.SZ_I18N.tr('ar', k) === null);
ok(missing.length === 0, 'all keys have en+ar translations' + (missing.length ? ': ' + missing.join(',') : ''));

// English fallback / restore
sandbox.szApplyLang('en', documentShim);
ok(docEl.dir === 'ltr', 'en restores dir=ltr');
ok(settings.textContent === 'Settings', 'en restores English text');
ok(sandbox.szT('nonexistent_key') === 'nonexistent_key', 'unknown key falls back to the key itself');

// popup.js uses szT for link-card dynamic strings
const popupSrc = fs.readFileSync(path.join(root, 'popup.js'), 'utf8');
ok((popupSrc.match(/szT\('/g) || []).length >= 8, 'popup.js calls szT for dynamic strings');
ok(popupSrc.includes('sz_ui_lang'), 'popup.js persists sz_ui_lang');

console.log(`${fail === 0 ? 'PASS' : 'FAIL'}: i18n (${pass} checks passed${fail ? `, ${fail} failed` : ''})`);
process.exit(fail ? 1 : 0);
