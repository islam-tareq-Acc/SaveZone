// Removed from popup.js in 1.9.19: the notification-sound code, kept so it can
// be put back. See sounds/README.md for where each piece goes.

  // ── Notification tones ────────────────────────────────────────────────
  // Generated on the fly, quiet, and off with one switch. The completion tone
  // is played by the background (the popup may be closed by then); the picker
  // tone is played here, where the click happened, so it is instant.
  let notificationSounds = true;
  let popupTonePlayed = false;

  // One tone per popup open: a new document per open, so the flag is the whole
  // dedupe. It waits for the saved setting so "sounds off" really is silent.
  function playPopupOpenTone() {
    if (popupTonePlayed || !notificationSounds) return;
    popupTonePlayed = true;
    try {
      if (window.SZ_TONES) window.SZ_TONES.play('popup');
    } catch (error) { /* a missing tone is not worth an error card */ }
  }

  try {
    chrome.storage.local.get('notificationSounds', (result) => {
      notificationSounds = result.notificationSounds !== false;
      const box = document.querySelector('#soundsToggle input');
      if (box) box.checked = notificationSounds;
      playPopupOpenTone();
    });
  } catch (error) { /* a reloaded extension keeps the default */ }
  // If storage never answers, the panel still gets its tone - once.
  setTimeout(playPopupOpenTone, 300);

  function showSoundsHint(text) {
    const row = document.getElementById('soundsHintRow');
    const hint = document.getElementById('soundsHint');
    if (!row || !hint) return;
    hint.textContent = text || '';
    row.style.display = text ? '' : 'none';
  }

  function testNotificationSound() {
    // Through the background and the offscreen document: the same path the
    // completion chime uses, so the switch proves the sound that matters.
    try {
      chrome.runtime.sendMessage({ type: 'TEST_TONE', kind: 'done' })
        .then((result) => showSoundsHint(result && result.ok ? '' : szT('sounds_failed')))
        .catch(() => showSoundsHint(szT('sounds_failed')));
    } catch (error) {
      showSoundsHint(szT('sounds_failed'));
    }
  }

  (function wireSoundsToggle() {
    const toggle = document.getElementById('soundsToggle');
    if (!toggle) return;
    const input = toggle.querySelector('input');
    toggle.addEventListener('click', (e) => e.stopPropagation());
    input.addEventListener('change', () => {
      notificationSounds = input.checked;
      try {
        chrome.storage.local.set({ notificationSounds: notificationSounds });
      } catch (error) { /* the switch still applies to this popup */ }
      if (!notificationSounds) { showSoundsHint(''); return; }
      playPickerTone();
      testNotificationSound();
    });
  })();

  // A sound that failed last time is worth saying once, where the switch is.
  try {
    chrome.storage.local.get('notificationSoundError', (result) => {
      if (result && result.notificationSoundError) showSoundsHint(szT('sounds_failed'));
    });
  } catch (error) { /* a reloaded extension keeps the popup quiet */ }

  function playPickerTone() {
    if (!notificationSounds) return;
    try {
      if (window.SZ_TONES) window.SZ_TONES.play('formats');
    } catch (error) { /* a missing tone is not worth an error card */ }
  }

  // Ask the background to watch for completions: it outlives this popup and
  // holds a long-poll open, so the chime still plays with the popup closed.
  function requestDownloadWatch(fresh = false) {
    try {
      // `fresh` means a download was just started: only then may a completion
      // from the last minute still chime. A plain open must not replay one.
      chrome.runtime.sendMessage({ type: 'WATCH_DOWNLOADS', fresh: !!fresh }).catch(() => {});
    } catch (error) { /* older browsers return undefined instead of a promise */ }
  }

