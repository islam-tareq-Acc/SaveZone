// Removed from offscreen.js in 1.9.19. See sounds/README.md.

    if (msg.op === 'tone') {
      // A notification chime: a short generated WAV on a media element, which
      // this document may play without a gesture. Say why if it cannot.
      if (typeof SZ_TONES === 'undefined') {
        sendResponse({ ok: false, reason: 'tones.js is not loaded' });
        return false;
      }
      const played = SZ_TONES.play(msg.kind);
      sendResponse({ ok: !!played, reason: played ? '' : (SZ_TONES.lastError() || 'blocked') });
      return false;
    }
