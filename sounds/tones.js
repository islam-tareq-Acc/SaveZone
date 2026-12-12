/* Short notification tones, generated on the fly.
 *
 * No audio file to ship, no network, nothing to keep in sync.
 *
 * Playback is a media element, not an AudioContext. An extension's offscreen
 * document can play a media element without a user gesture (that is how the
 * mini player already works), but a fresh AudioContext in a document that has
 * never been clicked starts suspended and never resumes - which is exactly why
 * the completion chime was silent in 1.9.16. The oscillator path stays as a
 * fallback for a document that does have a gesture. */
(function (root) {
  'use strict';

  const VOLUME = 0.35;          // clearly audible at a normal system volume
  const SAMPLE_RATE = 44100;
  const NOTE_SECONDS = 0.26;

  const TONES = {
    // the extension panel opened: one low, soft note
    popup: [{ freq: 520, at: 0 }],
    // the picker opened: one short note, higher than the panel's
    formats: [{ freq: 660, at: 0 }],
    // a download finished: two rising notes
    done: [{ freq: 880, at: 0 }, { freq: 1320, at: 0.13 }],
    // a download failed: two falling notes, lower
    error: [{ freq: 420, at: 0 }, { freq: 280, at: 0.15 }]
  };

  const cache = new Map();
  let lastError = '';

  function encodeWav(notes) {
    const length = Math.max(...notes.map((note) => note.at)) + NOTE_SECONDS + 0.06;
    const frames = Math.ceil(SAMPLE_RATE * length);
    const samples = new Float32Array(frames);
    for (const note of notes) {
      const start = Math.floor(note.at * SAMPLE_RATE);
      const span = Math.floor(NOTE_SECONDS * SAMPLE_RATE);
      for (let i = 0; i < span && start + i < frames; i += 1) {
        const t = i / SAMPLE_RATE;
        // 8 ms attack so it does not click, then a fast decay.
        const env = Math.min(1, t / 0.008) * Math.exp(-t / 0.07);
        samples[start + i] += Math.sin(2 * Math.PI * note.freq * t) * env;
      }
    }
    let peak = 0;
    for (const sample of samples) peak = Math.max(peak, Math.abs(sample));
    const scale = peak > 0 ? 0.9 / peak : 0;

    const data = new Int16Array(frames);
    for (let i = 0; i < frames; i += 1) {
      data[i] = Math.max(-32767, Math.min(32767, Math.round(samples[i] * scale * 32767)));
    }

    const buffer = new ArrayBuffer(44 + data.length * 2);
    const view = new DataView(buffer);
    const ascii = (offset, text) => {
      for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
    };
    ascii(0, 'RIFF');
    view.setUint32(4, 36 + data.length * 2, true);
    ascii(8, 'WAVE');
    ascii(12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);              // PCM
    view.setUint16(22, 1, true);              // mono
    view.setUint32(24, SAMPLE_RATE, true);
    view.setUint32(28, SAMPLE_RATE * 2, true); // byte rate
    view.setUint16(32, 2, true);              // block align
    view.setUint16(34, 16, true);             // bits per sample
    ascii(36, 'data');
    view.setUint32(40, data.length * 2, true);
    for (let i = 0; i < data.length; i += 1) view.setInt16(44 + i * 2, data[i], true);
    return buffer;
  }

  function sourceFor(kind) {
    if (cache.has(kind)) return cache.get(kind);
    const buffer = encodeWav(TONES[kind] || TONES.done);
    let source = '';
    try {
      source = root.URL && typeof root.URL.createObjectURL === 'function' && typeof root.Blob === 'function'
        ? root.URL.createObjectURL(new root.Blob([buffer], { type: 'audio/wav' }))
        : '';
    } catch (error) {
      source = '';
    }
    if (!source) {
      // No Blob support: a data URI of the same bytes.
      const bytes = new Uint8Array(buffer);
      let binary = '';
      for (let i = 0; i < bytes.length; i += 0x8000) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      }
      source = 'data:audio/wav;base64,' + root.btoa(binary);
    }
    cache.set(kind, source);
    return source;
  }

  function oscillatorFallback(notes) {
    const Ctor = root.AudioContext || root.webkitAudioContext;
    if (!Ctor) return false;
    try {
      const ctx = new Ctor();
      if (ctx.state === 'suspended' && typeof ctx.resume === 'function') ctx.resume().catch(() => {});
      const start = ctx.currentTime + 0.01;
      for (const note of notes) {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        const at = start + note.at;
        osc.type = 'sine';
        osc.frequency.setValueAtTime(note.freq, at);
        gain.gain.setValueAtTime(0.0001, at);
        gain.gain.exponentialRampToValueAtTime(VOLUME, at + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, at + NOTE_SECONDS);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(at);
        osc.stop(at + NOTE_SECONDS + 0.02);
      }
      return true;
    } catch (error) {
      lastError = String((error && error.message) || error);
      return false;
    }
  }

  function play(kind) {
    const notes = TONES[kind] || TONES.done;
    lastError = '';
    const AudioCtor = root.Audio;
    if (typeof AudioCtor === 'function') {
      try {
        const element = new AudioCtor(sourceFor(kind));
        element.volume = VOLUME;
        const started = element.play();
        if (started && typeof started.catch === 'function') {
          started.catch((error) => {
            // Autoplay refused or the element failed: try the oscillator.
            lastError = String((error && error.message) || error);
            oscillatorFallback(notes);
          });
        }
        return true;
      } catch (error) {
        lastError = String((error && error.message) || error);
      }
    }
    return oscillatorFallback(notes);
  }

  root.SZ_TONES = { play, TONES, VOLUME, lastError: () => lastError };
})(typeof globalThis !== 'undefined' ? globalThis : self);
