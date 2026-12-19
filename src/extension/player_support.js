/* Small helpers shared by content.js. Kept in their own file so the node tests
 * can load them without a DOM: media command sequencing (so a play() promise
 * that a newer pause/play/load has overtaken is recognised as stale instead of
 * surfacing as an uncaught AbortError) and the mini-player's on-screen maths. */
(function (root) {
  'use strict';

  function createMediaControl(log) {
    const logFn = typeof log === 'function' ? log : function () {};
    let sequence = 0;

    // Every play/pause is a new command. A play() promise that settles after a
    // newer command belongs to an intent the page already abandoned.
    function bump() { return ++sequence; }

    function pause(el, reason) {
      if (!el) return;
      bump();
      try {
        el.pause();
      } catch (e) {
        logFn('pause failed', reason, e && e.name);
      }
    }

    // Resolves to 'played' | 'superseded' | 'aborted' | 'blocked' and rejects
    // only for a real failure, so callers keep deciding what to do with those
    // (for example refetching a stream after NotSupportedError).
    function play(el, reason) {
      if (!el) return Promise.resolve('no-element');
      const mine = bump();
      let promise;
      try {
        promise = el.play();
      } catch (error) {
        return Promise.reject(error);
      }
      if (!promise || typeof promise.then !== 'function') return Promise.resolve('played');
      return promise.then(() => 'played', (error) => {
        const name = error && error.name;
        if (name === 'AbortError') {
          if (mine !== sequence) {
            logFn('play superseded by a newer command', reason);
            return 'superseded';
          }
          logFn('play aborted with no newer command', reason);
          return 'aborted';
        }
        if (name === 'NotAllowedError') {
          logFn('play blocked by the autoplay policy', reason);
          return 'blocked';
        }
        throw error;
      });
    }

    return { play, pause, bump, generation: function () { return sequence; } };
  }

  // How far a box has to move to sit fully inside the viewport with a margin.
  function clampDelta(rect, viewport, margin) {
    const m = typeof margin === 'number' ? margin : 8;
    const width = Math.max(1, viewport && viewport.width || 0);
    const height = Math.max(1, viewport && viewport.height || 0);
    const boxWidth = Math.max(0, rect && rect.width || 0);
    const boxHeight = Math.max(0, rect && rect.height || 0);
    let dx = 0;
    let dy = 0;
    if (boxWidth + 2 * m >= width) {
      dx = m - rect.left;
    } else if (rect.left < m) {
      dx = m - rect.left;
    } else if (rect.right > width - m) {
      dx = (width - m) - rect.right;
    }
    if (boxHeight + 2 * m >= height) {
      dy = m - rect.top;
    } else if (rect.top < m) {
      dy = m - rect.top;
    } else if (rect.bottom > height - m) {
      dy = (height - m) - rect.bottom;
    }
    return { dx: Math.round(dx), dy: Math.round(dy) };
  }

  // The floating player remembers where it sits relative to the viewport, so a
  // resize, a zoom change or a different window size keeps it in the same place.
  function toFractions(rect, viewport) {
    const width = Math.max(1, viewport && viewport.width || 0);
    const height = Math.max(1, viewport && viewport.height || 0);
    return {
      nx: (rect.left + rect.width / 2) / width,
      ny: (rect.top + rect.height / 2) / height
    };
  }

  function fromFractions(nx, ny, base, viewport, margin) {
    const width = Math.max(1, viewport && viewport.width || 0);
    const height = Math.max(1, viewport && viewport.height || 0);
    const x = nx * width - (base.left + base.width / 2);
    const y = ny * height - (base.top + base.height / 2);
    const placed = {
      left: base.left + x,
      top: base.top + y,
      right: base.left + x + base.width,
      bottom: base.top + y + base.height,
      width: base.width,
      height: base.height
    };
    const delta = clampDelta(placed, viewport, margin);
    return { x: Math.round(x + delta.dx), y: Math.round(y + delta.dy) };
  }

  // yt-dlp's own wording when a requested format id does not exist for a video.
  // The engine passes that message through, so the page can recognise it and ask
  // once more with the engine's own choice instead of failing the video.
  function isFormatErrorDetail(text) {
    if (!text) return false;
    const lower = String(text).toLowerCase();
    // Both the raw yt-dlp line and the engine's plain-English version count:
    // the engine maps its own errors before answering the extension.
    return lower.includes('requested format is not available')
      || lower.includes('requested format not available')
      || lower.includes('no video formats found')
      || lower.includes('no audio format found')
      || lower.includes('does not offer that format')
      || lower.includes('has no downloadable formats')
      || lower.includes('no audio track to download');
  }

  // Only a format the video was asked for can be fixed by asking again without
  // it. "No audio format found" means the video itself offered nothing
  // playable, so a second request just repeats the same 400.
  function isRetryableFormatDetail(text) {
    if (!isFormatErrorDetail(text)) return false;
    const lower = String(text).toLowerCase();
    return lower.includes('requested format')
      || lower.includes('does not offer that format');
  }

  root.SaveZonePlayerSupport = {
    createMediaControl: createMediaControl,
    isFormatErrorDetail: isFormatErrorDetail,
    isRetryableFormatDetail: isRetryableFormatDetail,
    clampDelta: clampDelta,
    toFractions: toFractions,
    fromFractions: fromFractions
  };
})(typeof globalThis !== 'undefined' ? globalThis : self);
