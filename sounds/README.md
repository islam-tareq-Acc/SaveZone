# Notification sounds - parked, not deleted

He asked for the three sounds to come out on 12 December and to work on them
the next morning at 10. Nothing was thrown away: the code that made them work
is in this folder, and this file is the checklist for putting it back.

The build that removed them is 1.9.19. Everything else from 1.9.14 to 1.9.18 is
still in place: the audio-format fix, the self-updating downloader, the context
guards, the bounded caches, the error surfacing.

## What the sounds were

| Sound | When | Tone |
| --- | --- | --- |
| panel | the extension panel opens | one low note, 520 Hz |
| formats | the format list opens | one short note, 660 Hz |
| done / error | a download finishes / fails | two rising notes / two falling notes |

All three were generated in the browser as a 16-bit WAV and played through a
media element at 35% volume, behind one setting (`notificationSounds`).

Two things that took a whole round to find, worth not repeating:

1. **A missing `<script>` is silent.** popup.html never loaded tones.js and the
   call was guarded, so the picker tone did nothing at all - no error, no
   console line. Any re-wire has to check the script tag first.
2. **A fresh AudioContext is suspended.** In the offscreen document, which
   nobody ever clicks, `new AudioContext()` starts suspended and never resumes.
   A media element is not blocked there (that is how the mini player already
   plays), which is why the tone is a WAV on an `<audio>` element, not an
   oscillator graph.

## What is in this folder

- `tones.js` - the generator. Works on its own; nothing else in the build needs it.
- `popup_sounds.js` - the popup block (setting, open tone, picker tone, the
  failure hint, the switch that tests the real path). Removed from popup.js.
- `popup.html.snippet` - the settings row, the hint row and the script tag.
- `background_sounds.js` - the `TEST_TONE` and `WATCH_DOWNLOADS` branches, the
  download watch loop, and the tone plumbing. Removed from background.js.
- `offscreen_tone.js` - the `op === 'tone'` branch. Removed from offscreen.js.
- `engine_watch_endpoint.py` - `GET /downloads/watch` and its helper. Removed
  from server.py.
- `test_tones.js`, `test_download_watch.js`, `test_download_watch.py` - the
  three suites that covered all of the above.

The i18n keys (`notification_sounds`, `sounds_failed`, `engine_restart_needed`)
were left in i18n.js - they are unused now and cost nothing.

## Putting it back

1. Copy `tones.js` to the project root and to `extension/`.
2. Add `"tones.js"` back to `FILES` in build_extension.py.
3. popup.html: add `<script src="tones.js"></script>` with the other scripts,
   and paste the two setting rows from `popup.html.snippet` above the
   "Subtitle languages" row.
4. popup.js: paste `popup_sounds.js` immediately before
   `function startDownloadsPolling(`, then add back the two calls and one line:
   - `playPickerTone();` right after the audio-format group renders, in both the
     link-format path and the video-format path;
   - `requestDownloadWatch(optimisticActive);` as the second line of
     `startDownloadsPolling`.
5. background.js: paste the two message branches just before the
   "Unhandled message types" comment, and the rest of `background_sounds.js` at
   the end of the file.
6. offscreen.js: paste `offscreen_tone.js` inside the `target === 'offscreen'`
   listener, after the `probe` branch. offscreen.html: add
   `<script src="tones.js"></script>` before offscreen.js.
7. server.py: paste `engine_watch_endpoint.py` above `@app.get("/downloads/status")`.
8. Move the three test files back into `tests/`.
9. Run `python -m pytest` and every `node tests/*.js`. The tones test parses the
   generated WAV and asserts popup.html loads tones.js - that assertion is the
   regression test for the silent-picker bug.
10. On his machine: reload the extension in chrome://extensions (popup.html is
    cached per load), then open the panel and use Settings -> Notification
    sounds to hear the sample.

## Known gap, if it is picked up again

Real audio output was never confirmed on his machine. The last three builds were
verified by parsing the generated WAV and by running the background worker in a
sandbox, not by hearing anything. If the panel note is inaudible tomorrow, check
in this order: the script tag in popup.html, the Notification sounds setting in
chrome.storage.local, the volume constant in tones.js, and whether the popup
document has user activation when the tone fires.
