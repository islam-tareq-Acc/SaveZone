/* SaveZone UI language (English / Arabic). Loaded before popup.js.
 * SZ_I18N holds static-string translations keyed by i18n keys used in
 * data-i18n / data-i18n-ph / data-i18n-title attributes in popup.html.
 * szT(key) translates dynamic strings; szApplyLang(lang) applies a language
 * to the document (text + direction). Choice persists in
 * chrome.storage.local under "sz_ui_lang". English ("en") is the default
 * and the fallback for any missing key. */
(function (root) {
  'use strict';
  const STR = {
    // header
    engine_offline: 'Engine offline',
    starting_engine: 'Starting engine...',
    title_copy_link: 'Copy video link + title',
    title_refresh: 'Refresh',
    title_setup: 'How to Setup',
    title_theme: 'Toggle light/dark mode',
    title_lang: 'Switch language / تغيير اللغة',
    // link card
    link_card_title: 'Download from a link',
    link_input_ph: 'Paste a video or audio link (not only YouTube)',
    fetch_btn: 'Fetch',
    // download panel
    download_media: 'Download Media',
    download_from_link: 'Download from link',
    tab_basic: 'Basic',
    tab_advanced: 'Advanced',
    fetching_formats: 'Fetching formats...',
    playlist: 'Playlist',
    resolving: 'Resolving…',
    audio: '🎵 Audio',
    video: '🎬 Video',
    back_to_formats: '← Back to formats',
    dl_full_playlist: '🎼 Download full playlist — pick quality',
    video_plain: '📹 Video',
    // settings
    settings: 'Settings',
    global_enable: 'Global Extension Enable',
    global_enable_hint: 'Default state for newly opened tabs',
    save_location: 'Save Location',
    browse: '📁 Browse…',
    default: 'Default',
    save: 'Save',
    save_subtitles: 'Save subtitles',
    subtitle_languages: 'Subtitle languages',
    audio_language: 'Audio Language',
    original: 'Original',
    default_quality: 'Default Quality',
    q_best: 'Best',
    q_high: 'High',
    q_medium: 'Medium',
    q_low: 'Low',
    default_speed: 'Default Speed',
    auto_play: 'Auto Play',
    miniplayer_opacity: 'Miniplayer Opacity',
    overlay_style: 'Overlay Style',
    ov_thumbnail: 'Thumbnail',
    ov_minimal: 'Minimal',
    ov_waveform: 'Waveform',
    ov_gradient: 'Gradient',
    rtl_title: 'RTL Title',
    focus_mode: 'Focus Mode',
    focus_hint: 'Hide distracting YouTube elements for a cleaner listening experience.',
    comments: 'Comments',
    sidebar: 'Sidebar',
    end_screen: 'End Screen',
    shorts: 'Shorts',
    reset_default: 'Reset to Default',
    // history / stats
    listening_history: 'Listening History',
    range_all: 'All time',
    range_today: 'Today',
    range_yesterday: 'Yesterday',
    range_24h: 'Last 24 Hours',
    range_7d: 'Last 7 Days',
    range_14d: 'Last 14 Days',
    range_30d: 'Last 30 Days',
    range_month: 'This Month',
    range_last_month: 'Last Month',
    start_date: 'Start Date',
    end_date: 'End Date',
    apply: 'Apply',
    bandwidth_saved: 'Bandwidth saved',
    vs: 'vs',
    time_listened: 'Time listened',
    duration: 'Duration',
    used: 'Used',
    daily_listening: 'Daily listening · last 7 days',
    reset_history: 'Reset History',
    playlists: 'Playlists',
    active_downloads: 'Active Downloads',
    recent_activity: 'Recent Activity',
    stats: 'Stats',
    show_player: 'Show Player',
    download_av: 'Download Audio/Video',
    // footer / dialog / setup
    enhanced_by: 'Enhanced by',
    based_on: 'Based on SaveZone by',
    cancel: 'Cancel',
    confirm: 'Confirm',
    temp_session: 'Temporary Session',
    setup_title: 'Local engine setup',
    setup_intro: 'The audio engine runs on your computer, not in the browser alone.',
    setup_windows: 'Windows: open the parent SaveZone folder',
    setup_run: 'Run',
    setup_once_then: 'once, then',
    setup_keep_open: 'Keep the engine window open while using SaveZone.',
    setup_stop: 'Stop it with',
    setup_optional: 'Optional:',
    setup_autologin: 'starts it minimized at sign-in.',
    setup_linux: 'Linux/macOS: use the shell scripts in the parent project folder.',
    got_it: 'Got it',
    restricted: 'Feature restricted to YouTube video pages.',
    // dynamic (popup.js via szT)
    err_link_unsupported: 'This link is not supported.',
    err_no_formats: 'No downloadable formats found for this link.',
    err_read_link: 'Could not read this link.',
    err_paste_first: 'Paste a link first.',
    err_http_only: 'Only http(s) links are supported.',
    err_engine_outdated_1: 'Your SaveZone engine is outdated',
    err_engine_outdated_2: '. Stop it (STOP_SaveZone.cmd), then start it again from the new SaveZone folder and retry.',
    running: 'running',
    setup_run_html: 'Run <b>SETUP_Windows.cmd</b> once, then <b>START_SaveZone.cmd</b>.',
    setup_stop_html: 'Stop it with <b>STOP_SaveZone.cmd</b>. For help, open <b>START_HERE_AR.html</b>.',
    setup_optional_html: 'Optional: <b>ENABLE_StartAtLogin.cmd</b> starts it minimized at sign-in.',
  };
  const AR = {
    engine_offline: 'المحرك غير متصل',
    starting_engine: 'جاري تشغيل المحرك...',
    title_copy_link: 'نسخ رابط الفيديو والعنوان',
    title_refresh: 'تحديث',
    title_setup: 'طريقة الإعداد',
    title_theme: 'تبديل الوضع الفاتح/الداكن',
    title_lang: 'Switch language / تغيير اللغة',
    link_card_title: 'التحميل من رابط',
    link_input_ph: 'الصق أي رابط (يوتيوب، ساوندكلاود، ...)',
    fetch_btn: 'جلب',
    download_media: 'تحميل الوسائط',
    download_from_link: 'التحميل من رابط',
    tab_basic: 'أساسي',
    tab_advanced: 'متقدم',
    fetching_formats: 'جاري جلب الصيغ...',
    playlist: 'قائمة تشغيل',
    resolving: 'جاري المعالجة…',
    audio: '🎵 صوت',
    video: '🎬 فيديو',
    back_to_formats: '→ رجوع إلى الصيغ',
    dl_full_playlist: '🎼 تحميل قائمة التشغيل كاملة — اختر الجودة',
    video_plain: '📹 فيديو',
    settings: 'الإعدادات',
    global_enable: 'تفعيل الإضافة',
    global_enable_hint: 'الحالة الافتراضية للتبويبات الجديدة',
    save_location: 'مكان الحفظ',
    browse: '📁 استعراض…',
    default: 'افتراضي',
    save: 'حفظ',
    save_subtitles: 'حفظ الترجمة',
    subtitle_languages: 'لغات الترجمة',
    audio_language: 'لغة الصوت',
    original: 'الأصلية',
    default_quality: 'الجودة الافتراضية',
    q_best: 'الأفضل',
    q_high: 'عالية',
    q_medium: 'متوسطة',
    q_low: 'منخفضة',
    default_speed: 'السرعة الافتراضية',
    auto_play: 'تشغيل تلقائي',
    miniplayer_opacity: 'شفافية المشغل المصغر',
    overlay_style: 'نمط الغلاف',
    ov_thumbnail: 'مصغرة',
    ov_minimal: 'بسيط',
    ov_waveform: 'موجي',
    ov_gradient: 'متدرج',
    rtl_title: 'عنوان من اليمين لليسار',
    focus_mode: 'وضع التركيز',
    focus_hint: 'إخفاء عناصر يوتيوب المشتتة لتجربة استماع أنظف.',
    comments: 'التعليقات',
    sidebar: 'الشريط الجانبي',
    end_screen: 'شاشة النهاية',
    shorts: 'شورتس',
    reset_default: 'إعادة للافتراضي',
    listening_history: 'سجل الاستماع',
    range_all: 'كل الوقت',
    range_today: 'اليوم',
    range_yesterday: 'أمس',
    range_24h: 'آخر ٢٤ ساعة',
    range_7d: 'آخر ٧ أيام',
    range_14d: 'آخر ١٤ يومًا',
    range_30d: 'آخر ٣٠ يومًا',
    range_month: 'هذا الشهر',
    range_last_month: 'الشهر الماضي',
    start_date: 'تاريخ البدء',
    end_date: 'تاريخ الانتهاء',
    apply: 'تطبيق',
    bandwidth_saved: 'البيانات الموّفرة',
    vs: 'مقابل',
    time_listened: 'وقت الاستماع',
    duration: 'المدة',
    used: 'المستخدم',
    daily_listening: 'الاستماع اليومي · آخر ٧ أيام',
    reset_history: 'مسح السجل',
    playlists: 'قوائم التشغيل',
    active_downloads: 'التحميلات النشطة',
    recent_activity: 'النشاط الأخير',
    stats: 'الإحصائيات',
    show_player: 'إظهار المشغل',
    download_av: 'تحميل صوت/فيديو',
    enhanced_by: 'تطوير',
    based_on: 'مبني على SaveZone بواسطة',
    cancel: 'إلغاء',
    confirm: 'تأكيد',
    temp_session: 'جلسة مؤقتة',
    setup_title: 'إعداد المحرك المحلي',
    setup_intro: 'محرك الصوت يعمل على جهازك، وليس في المتصفح وحده.',
    setup_windows: 'ويندوز: افتح مجلد SaveZone الرئيسي',
    setup_run: 'شغّل',
    setup_once_then: 'مرة واحدة، ثم',
    setup_keep_open: 'أبقِ نافذة المحرك مفتوحة أثناء استخدام SaveZone.',
    setup_stop: 'أوقفه بواسطة',
    setup_optional: 'اختياري:',
    setup_autologin: 'لتشغيله مصغرًا عند تسجيل الدخول.',
    setup_linux: 'لينكس/ماك: استخدم سكربتات الشل في مجلد المشروع الرئيسي.',
    got_it: 'فهمت',
    restricted: 'الميزة متاحة فقط في صفحات فيديو يوتيوب.',
    err_link_unsupported: 'هذا الرابط غير مدعوم.',
    err_no_formats: 'لا توجد صيغ قابلة للتحميل لهذا الرابط.',
    err_read_link: 'تعذّرت قراءة هذا الرابط.',
    err_paste_first: 'الصق رابطًا أولًا.',
    err_http_only: 'الروابط المدعومة http(s) فقط.',
    err_engine_outdated_1: 'نسخة محرك SaveZone قديمة',
    err_engine_outdated_2: '. أوقفه (STOP_SaveZone.cmd)، ثم شغّله مجددًا من مجلد SaveZone الجديد وأعد المحاولة.',
    running: 'الحالية',
    setup_run_html: 'شغّل <b>SETUP_Windows.cmd</b> مرة واحدة، ثم <b>START_SaveZone.cmd</b>.',
    setup_stop_html: 'أوقفه بواسطة <b>STOP_SaveZone.cmd</b>. للمساعدة، افتح <b>START_HERE_AR.html</b>.',
    setup_optional_html: 'اختياري: <b>ENABLE_StartAtLogin.cmd</b> لتشغيله مصغرًا عند تسجيل الدخول.',
  };
  function tr(lang, key) {
    if (lang === 'ar' && Object.prototype.hasOwnProperty.call(AR, key)) return AR[key];
    return Object.prototype.hasOwnProperty.call(STR, key) ? STR[key] : null;
  }
  function szT(key) {
    const lang = root.SZ_LANG || 'en';
    const v = tr(lang, key);
    return v === null ? key : v;
  }
  function szApplyLang(lang, doc) {
    doc = doc || (typeof document !== 'undefined' ? document : null);
    root.SZ_LANG = lang === 'ar' ? 'ar' : 'en';
    if (!doc) return;
    doc.documentElement.lang = root.SZ_LANG;
    doc.documentElement.dir = root.SZ_LANG === 'ar' ? 'rtl' : 'ltr';
    doc.querySelectorAll('[data-i18n]').forEach((el) => {
      const v = tr(root.SZ_LANG, el.getAttribute('data-i18n'));
      if (v !== null) el.textContent = v;
    });
    doc.querySelectorAll('[data-i18n-html]').forEach((el) => {
      const v = tr(root.SZ_LANG, el.getAttribute('data-i18n-html'));
      if (v !== null) el.innerHTML = v;
    });
    doc.querySelectorAll('[data-i18n-ph]').forEach((el) => {
      const v = tr(root.SZ_LANG, el.getAttribute('data-i18n-ph'));
      if (v !== null) el.setAttribute('placeholder', v);
    });
    doc.querySelectorAll('[data-i18n-title]').forEach((el) => {
      const v = tr(root.SZ_LANG, el.getAttribute('data-i18n-title'));
      if (v !== null) el.setAttribute('title', v);
    });
  }
  root.SZ_I18N = { STR, AR, tr, szT, szApplyLang };
  root.szT = szT;
  root.szApplyLang = szApplyLang;
})(typeof window !== 'undefined' ? window : globalThis);
