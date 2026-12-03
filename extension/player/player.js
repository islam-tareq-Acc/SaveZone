// 1.9.6: apply saved UI language (shared i18n with the popup)
try {
  chrome.storage.local.get('sz_ui_lang', (res) => {
    const lang = res && res.sz_ui_lang === 'ar' ? 'ar' : 'en';
    if (typeof szApplyLang === 'function') szApplyLang(lang);
  });
} catch (e) { }
// SaveZone - Standalone Player Script
(function() {
  let audioElement = null;
  let currentTrack = null;
  let isMuted = false;
  let previousVolume = 100;

  function $(sel) {
    return document.querySelector('#yt-audio-player ' + sel);
  }

  function formatTime(seconds) {
    if (!seconds || isNaN(seconds)) return '0:00';
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, '0')}`;
  }

  function updatePlayPauseIcon(isPlaying) {
    const playIcon = $('.icon-play');
    const pauseIcon = $('.icon-pause');
    if (playIcon) playIcon.style.display = isPlaying ? 'none' : 'block';
    if (pauseIcon) pauseIcon.style.display = isPlaying ? 'block' : 'none';
  }

  function updateVolumeIcon(muted) {
    const onIcon = $('.volume-on-icon');
    const offIcon = $('.volume-off-icon');
    if (onIcon) onIcon.style.display = muted ? 'none' : 'block';
    if (offIcon) offIcon.style.display = muted ? 'block' : 'none';
  }

  function closeAllPopovers() {
    const popover = $('#settingsPopover');
    if (popover) popover.style.display = 'none';
  }

  window.initAudioPlayer = function(trackInfo) {
    if (!trackInfo || !trackInfo.url) return;
    currentTrack = trackInfo;

    if (!audioElement) {
      audioElement = new Audio();
      audioElement.crossOrigin = 'anonymous';
      audioElement.addEventListener('timeupdate', updateProgress);
      audioElement.addEventListener('ended', onTrackEnded);
      audioElement.addEventListener('error', onTrackError);
    }

    audioElement.src = trackInfo.url;
    audioElement.play().catch(e => console.log('Play error:', e));
    updatePlayerUI(trackInfo);
  };

  function updatePlayerUI(trackInfo) {
    const player = $('#yt-audio-player');
    if (!player) return;
    player.style.display = 'block';

    const titleEl = $('#playerTitle');
    const infoEl = $('#playerInfo');
    const durationEl = $('#duration');

    if (titleEl) titleEl.textContent = trackInfo.title || 'YouTube Audio';
    if (infoEl) infoEl.textContent = trackInfo.artist || 'YouTube';
    if (durationEl && trackInfo.duration) {
      durationEl.textContent = formatTime(trackInfo.duration);
    }

    updatePlayPauseIcon(true);
  }

  function updateProgress() {
    if (!audioElement) return;
    const fill = $('#progressFill');
    const thumb = $('#progressThumb');
    const timeEl = $('#currentTime');
    const durEl = $('#duration');

    if (audioElement.duration) {
      const pct = audioElement.currentTime / audioElement.duration * 100;
      if (fill) fill.style.width = pct + '%';
      if (thumb) thumb.style.insetInlineStart = pct + '%';
    }
    if (timeEl) timeEl.textContent = formatTime(audioElement.currentTime);
    if (durEl && audioElement.duration) durEl.textContent = formatTime(audioElement.duration);
  }

  function onTrackEnded() {
    updatePlayPauseIcon(false);
  }

  function onTrackError(e) {
    console.log('Audio error:', e);
  }

  window.togglePlayPause = function() {
    if (!audioElement) return false;
    if (audioElement.paused) {
      audioElement.play();
      updatePlayPauseIcon(true);
      return true;
    } else {
      audioElement.pause();
      updatePlayPauseIcon(false);
      return false;
    }
  };

  window.seekTo = function(position) {
    if (!audioElement || !audioElement.duration) return;
    audioElement.currentTime = position * audioElement.duration;
  };

  window.setVolume = function(value) {
    if (!audioElement) return;
    audioElement.volume = value / 100;
    const slider = $('#volume');
    if (slider) {
      slider.value = value;
      slider.style.setProperty('--vol-percent', value + '%');
    }
  };

  window.closePlayer = function() {
    const player = $('#yt-audio-player');
    if (player) player.style.display = 'none';
    if (audioElement) {
      audioElement.pause();
      audioElement.src = '';
    }
  };

  // Event bindings when DOM is ready
  document.addEventListener('DOMContentLoaded', () => {
    // Close
    const closeBtn = $('#playerClose');
    if (closeBtn) closeBtn.addEventListener('click', window.closePlayer);

    // Play/Pause
    const playBtn = $('#play');
    if (playBtn) playBtn.addEventListener('click', window.togglePlayPause);

    // Rewind
    const rewindBtn = $('#rewind');
    if (rewindBtn) {
      rewindBtn.addEventListener('click', () => {
        if (audioElement && isFinite(audioElement.currentTime)) {
          audioElement.currentTime = Math.max(0, audioElement.currentTime - 10);
        }
      });
    }

    // Forward
    const forwardBtn = $('#forward');
    if (forwardBtn) {
      forwardBtn.addEventListener('click', () => {
        if (audioElement && isFinite(audioElement.duration) && isFinite(audioElement.currentTime)) {
          audioElement.currentTime = Math.min(audioElement.duration, audioElement.currentTime + 10);
        }
      });
    }

    // Progress seek
    const progress = $('#playerProgress');
    if (progress) {
      progress.addEventListener('click', (e) => {
        if (!audioElement || !isFinite(audioElement.duration)) return;
        const rect = progress.getBoundingClientRect();
        const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
        const rtl = getComputedStyle(progress).direction === 'rtl';
        audioElement.currentTime = (rtl ? 1 - frac : frac) * audioElement.duration;
      });
    }

    // Mute/Unmute
    const muteBtn = $('#muteBtn');
    if (muteBtn) {
      muteBtn.addEventListener('click', () => {
        isMuted = !isMuted;
        const vol = isMuted ? 0 : previousVolume;
        updateVolumeIcon(isMuted);
        window.setVolume(vol);
      });
    }

    // Volume slider
    const volumeSlider = $('#volume');
    if (volumeSlider) {
      volumeSlider.style.setProperty('--vol-percent', '100%');
      volumeSlider.addEventListener('input', () => {
        const val = parseInt(volumeSlider.value);
        volumeSlider.style.setProperty('--vol-percent', val + '%');
        if (val > 0) {
          isMuted = false;
          previousVolume = val;
          updateVolumeIcon(false);
        }
        if (audioElement) audioElement.volume = val / 100;
      });
    }

    // Settings popover
    const settingsBtn = $('#settingsBtn');
    const settingsPopover = $('#settingsPopover');
    if (settingsBtn && settingsPopover) {
      settingsBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const isVisible = settingsPopover.style.display === 'flex';
        closeAllPopovers();
        if (!isVisible) settingsPopover.style.display = 'flex';
      });
    }

    document.addEventListener('click', closeAllPopovers);
    if (settingsPopover) {
      settingsPopover.addEventListener('click', (e) => e.stopPropagation());
    }

    // Quality / Speed selectors
    const qualitySelect = $('#audioQuality');
    const speedSelect = $('#playbackSpeed');
    if (qualitySelect) {
      qualitySelect.addEventListener('change', () => {
        // Notify parent page / content script
        window.postMessage({ type: 'CHANGE_FORMAT', formatId: qualitySelect.value }, '*');
      });
    }
    if (speedSelect) {
      speedSelect.addEventListener('change', () => {
        window.postMessage({ type: 'SET_SPEED', speed: parseFloat(speedSelect.value) }, '*');
      });
    }
  });
})();
