/* SaveZone - page detector for sites the user enabled (#21).
 *
 * Registered only for origins the user ticked in the popup. It reads the page
 * for media URLs and, when it finds one, shows a single "Download with
 * SaveZone" button. Nothing here runs on any other site.
 */
(function (root) {
  'use strict';

  const BUTTON_ID = 'savezone-detect-btn';
  const TOAST_ID = 'savezone-detect-toast';
  const MEDIA_LINK = /\.(mp4|webm|m4a|mp3)(?:[?#]|$)/i;

  function addMedia(found, value) {
    if (typeof value !== 'string') return;
    const url = value.trim();
    if (!url) return;
    if (/^(blob|data|javascript):/i.test(url)) return;
    if (!found.includes(url)) found.push(url);
  }

  function findMediaCandidates(doc) {
    const found = [];
    if (!doc || typeof doc.querySelectorAll !== 'function') return found;
    const each = (selector, handler) => {
      const nodes = doc.querySelectorAll(selector);
      if (nodes && typeof nodes.forEach === 'function') nodes.forEach(handler);
    };

    each('video[src]', (el) => addMedia(found, el && (el.currentSrc || el.src)));
    each('video source[src]', (el) => addMedia(found, el && el.src));
    each('audio[src], audio source[src]', (el) => addMedia(found, el && el.src));

    const meta = (selector) => {
      const node = doc.querySelector(selector);
      return node && node.content;
    };
    addMedia(found, meta('meta[property="og:video"]'));
    addMedia(found, meta('meta[property="og:video:secure_url"]'));
    addMedia(found, meta('meta[name="twitter:player:stream"]'));

    each('a[href]', (el) => {
      if (!el) return;
      const raw = typeof el.getAttribute === 'function'
        ? el.getAttribute('href') || ''
        : el.href || '';
      if (MEDIA_LINK.test(raw)) addMedia(found, el.href || raw);
    });

    return found;
  }

  function showToast(text) {
    let toast = document.getElementById(TOAST_ID);
    if (!toast) {
      toast = document.createElement('div');
      toast.id = TOAST_ID;
      toast.style.cssText = [
        'position:fixed', 'bottom:64px', 'right:16px', 'z-index:2147483647',
        'background:#111827', 'color:#F8FAFC', 'font:12px/1.4 system-ui,sans-serif',
        'padding:8px 12px', 'border-radius:8px', 'box-shadow:0 8px 24px rgba(0,0,0,0.3)',
        'max-width:260px',
      ].join(';');
      document.body.appendChild(toast);
    }
    toast.textContent = text;
    clearTimeout(showToast.timer);
    showToast.timer = setTimeout(() => {
      if (toast.parentNode) toast.parentNode.removeChild(toast);
    }, 4000);
  }

  function removeButton() {
    const button = document.getElementById(BUTTON_ID);
    if (button && button.parentNode) button.parentNode.removeChild(button);
  }

  function installButton() {
    if (document.getElementById(BUTTON_ID)) return;
    const button = document.createElement('button');
    button.id = BUTTON_ID;
    button.type = 'button';
    button.textContent = 'Download with SaveZone';
    button.style.cssText = [
      'position:fixed', 'bottom:16px', 'right:16px', 'z-index:2147483647',
      'background:#2563EB', 'color:#fff', 'border:none', 'border-radius:9999px',
      'font:600 12px/1 system-ui,sans-serif', 'padding:10px 14px', 'cursor:pointer',
      'box-shadow:0 8px 24px rgba(37,99,235,0.35)',
    ].join(';');
    button.addEventListener('click', () => {
      try {
        chrome.runtime.sendMessage({ type: 'DOWNLOAD_LINK', url: location.href }, (response) => {
          if (chrome.runtime.lastError) return;
          if (response && response.success) {
            showToast('Download started');
          } else {
            showToast((response && response.error) || 'Could not start the download');
          }
        });
      } catch (e) {
        showToast('Could not start the download');
      }
    });
    document.body.appendChild(button);
  }

  function scan() {
    const candidates = findMediaCandidates(document);
    if (candidates.length) installButton();
    else removeButton();
    return candidates;
  }

  root.SaveZoneDetect = { findMediaCandidates, scan };

  if (typeof document !== 'undefined' && typeof chrome !== 'undefined'
      && chrome.runtime && chrome.runtime.id) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', scan, { once: true });
    } else {
      scan();
    }
  }
})(typeof globalThis !== 'undefined' ? globalThis : this);
