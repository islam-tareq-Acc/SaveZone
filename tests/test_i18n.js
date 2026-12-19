// i18n: Arabic applies to a DOM snapshot of the real popup.html, English stays intact.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = require('./paths').extension;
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
ok(runHtml && runHtml.innerHTML.includes('<b>launchers/windows/SETUP_Windows.cmd</b>') && runHtml.innerHTML.includes('شغّل'), 'html variant keeps markup, translates text');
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

// 1.9.6: every new full-coverage key exists in both languages
const newKeys = ['col_id','col_quality','col_fps','col_bitrate','col_audio','col_codec','col_size','col_container','best_audio','merged_badge','group_video','group_audio_only','no_formats','err_fetch_formats','no_video','dl_start_failed','already_downloaded','renamed_old','download_started','file_exists_msg','download_anyway','err_engine_start','audio_lang_current','original_only','no_dubbed','settings_cleared','enter_folder','invalid_path','unknown_error','engine_unreachable','choose_folder','no_folder_chosen','folder_window_open','folder_window_unavail','popup_refreshed','open_youtube_first','copied_link','could_not_copy','resolve_failed','reresolving','resolve_failed2','pick_quality','playlist_failed','engine_reach_failed','pausing_after','cancel_batch_q','cancel_batch','keep_going','delete_history_q','delete_word','reset_settings_q','reset_word','videos_count','playlist_started','per_video','total_word','pl_download_q','download_n','engine_word','range_today','range_yesterday','range_24h','range_7d','range_14d','range_30d','range_month','range_lastmonth','range_all','range_overall','adv_title','loading_word','filter_ph','has_size','has_audio','fetching_ydl','adv_hint','formats_count_one','formats_count_two','formats_count_few','formats_count_many','err_loading_formats','no_formats_open_popup','done_check','video_tab','audio_tab','no_track','waiting','quality_word','speed_word','low_word','medium_word','high_word','audio_quality_title','playback_speed_title'];
const missing196 = newKeys.filter(k => sandbox.SZ_I18N.tr('en', k) === null || sandbox.SZ_I18N.tr('ar', k) === null);
ok(missing196.length === 0, '1.9.6 keys all have en+ar translations' + (missing196.length ? ': ' + missing196.join(',') : ''));
// every szT key used in popup.js / advanced.js exists in both languages
const advSrc = fs.readFileSync(path.join(root, 'advanced.js'), 'utf8');
const usedKeys = [...new Set([...popupSrc.matchAll(/szT\('([^']+)'\)/g), ...advSrc.matchAll(/szT\('([^']+)'\)/g)].map(m => m[1]))];
const missingUsed = usedKeys.filter(k => sandbox.SZ_I18N.tr('en', k) === null || sandbox.SZ_I18N.tr('ar', k) === null);
ok(missingUsed.length === 0, 'all szT keys used in popup.js/advanced.js exist in en+ar' + (missingUsed.length ? ': ' + missingUsed.join(',') : ''));
// Arabic values actually contain Arabic for core new UI strings
['col_quality','best_audio','merged_badge','group_audio_only','download_anyway','adv_title','video_tab','no_track'].forEach(k => {
  const v = sandbox.SZ_I18N.tr('ar', k);
  ok(v && /[\u0600-\u06FF]/.test(v), 'ar translation is Arabic: ' + k);
});
// advanced.html and player/player.html load i18n.js
const advHtml = fs.readFileSync(path.join(root, 'advanced.html'), 'utf8');
ok(advHtml.includes('i18n.js') && advHtml.includes('data-i18n'), 'advanced.html is wired for i18n');
const playerHtml = fs.readFileSync(path.join(root, 'player', 'player.html'), 'utf8');
ok(playerHtml.includes('i18n.js') && playerHtml.includes('data-i18n'), 'player.html is wired for i18n');

console.log(`${fail === 0 ? 'PASS' : 'FAIL'}: i18n (${pass} checks passed${fail ? `, ${fail} failed` : ''})`);
process.exit(fail ? 1 : 0);
