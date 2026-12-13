> Numbering: the version stays 1.1.0, in this build and in the upstream branch. Changes do not bump it.

# A playlist batch asks for a quality every video can give 1.1.0, 13 December 2026

- The playlist picker was drawn from the playlist's FIRST video, and the batch then asked every other video for that video's exact format id. A video without it answered "Requested format is not available", which the popup showed as "This video does not offer that format. Pick another quality" — the red line you saw after pressing Fetch on the YouTube playlist. The picker now sends the quality itself (height, frame rate, bitrate), and the engine builds a selector whose first choice is the format the picker offered and whose later choices every entry can satisfy: the picked height when the video has it, the closest it does have when it does not, and a complete file when the site offers no separate audio stream. One batch, one quality, and each video answers with what it has instead of failing.
- The quality rows now say "up to 1080p" instead of "1080p", because that is what they produce, and a line under the list says each video gets that quality or the best it has. The size next to each row is still an estimate from the first video.
- An audio batch still never reaches for a complete video file: its selector stays on audio-only streams, and a video with no audio-only stream goes through the complete-file path that extracts the track to m4a, so the saved file is audio either way.
- A rollback no longer sets the "restart to finish the update" flag. The update never took effect in the running engine and the files were put back to the version it is already running, so there was nothing to finish and the footer said otherwise until the next engine start.
- Verified: unit tests over a playlist whose entries have different format sets (no audio-only stream, no high resolution, a single short file), and real downloads driven through the batch worker with ffprobe on every file — four video files at 1080/360/360/240 with audio, four audio files with no video stream. Not verified: a real YouTube playlist on Windows.

# A refusal means no cookies, and the session says which site it is 1.1.0, 12 December 2026

- The refusal is now real, not just a sentence. When you decline the permission Chrome asks for, that link is resolved and downloaded with no cookie file at all: the saved session is not used for it even when the file already holds cookies for that site, and the cookies the download itself receives are not written back. Before this the engine still loaded the saved file, so the popup's "it will download without them" was only half true. The engine's link endpoints take a cookies flag, the popup sends the decision it already made, and tests pin both the flag and the wording.
- The session status names the site. Saving cookies for a site other than YouTube used to leave Settings saying the browser was not signed in to YouTube, which was wrong. The engine now reports which sites the cookie file really holds, and the panel lists them, so a session for one site is never presented as a sign-in somewhere else.
- PRIVACY.md and both READMEs describe the refusal path and the per-site status exactly as they behave.

# The session cookie file, honestly documented and properly scoped 1.1.0, 12 December 2026

- PRIVACY.md now documents the cookie permission and the session cookie file: where it lives, that it is plaintext with 0600 permissions, that it is kept until Stop or Clear, and that yt-dlp sends those cookies to YouTube and to any site represented in the file. The document date moves from 8 December to 12 December.
- The scope mismatch is fixed by asking, not by widening. Reading a site's cookies needs host permission for that site, and the manifest only had YouTube, so the "cookies for any site" feature was silently doing nothing elsewhere. Now the manifest declares optional host permissions and the extension asks Chrome for the one host you pasted, at the moment you press Fetch. Refuse and the download still runs without cookies. Nothing asks for all_urls, and nothing is granted up front.
- The cookie file moved out of the roaming settings folder: `%LOCALAPPDATA%\SaveZone\session_cookies.txt` on Windows, `~/.local/state/savezone/session_cookies.txt` on Linux. An existing file is moved once at startup so a signed-in session is not lost.
- The cookies are refreshed only when the engine reports them older than SESSION_COOKIES_MAX_AGE_S, instead of on every popup open and every batch.
- Both READMEs have a section on the feature: what it does, where the file is, and how to clear it.

# The review's five items 1.1.0, 12 December 2026

- verify() compared the release string PyPI reports with the one the module reports. PyPI says 2026.12.6, the module says 2026.12.06, so every release with a single-digit month or day was installed and rolled straight back. It now compares the parsed numbers, and a test covers exactly that pair.
- A rollback put yt_dlp/ back but left yt_dlp-*.dist-info from the new release, so the metadata still reported the version that had just been removed: /ping lied and the next check decided it was up to date and never tried again. The backup now carries the metadata folder too, the rollback replaces it, and if a backup has no metadata (an older one) pip is asked to rewrite the record. Tested by checking what importlib.metadata reports after a simulated rollback, and what the next check decides.
- The popup said "restart to finish the update" forever, because pending_restart was only ever cleared by a rollback. The engine now clears it at startup when the version it is running is the one that was installed, with a test for both directions.
- PRIVACY.md claimed there was no other outbound traffic while the engine was calling PyPI at startup and every 24 hours and installing updates. It now lists that traffic, what it contains, the opt-out (SAVEZONE_NO_UPDATE_CHECK=1), and the fact that a rollback is local. Both READMEs describe the automatic update instead of telling people to do it by hand.
- sounds/ and tests/test_sounds_off.js are out of this branch, and the CI node --check runs over every JS file again. The parked work is kept on the sounds-parked branch and in savezone-sounds-parked.tar.gz; the file that the exclusion was hiding, sounds/background_sounds.js, does not parse on its own, which is why it could not stay.

# A stale player is refreshed, not blamed on him 1.1.0, 12 December 2026

- "Server returned 400: {"detail":"The page needs to be reloaded"}" is gone. YouTube sends that answer when the player data it was handed is out of date, and the popup was printing the engine's raw reply.
- The engine now treats it as a retryable client problem: the playback path walks its next client instead of stopping at the first stale answer, and the code it returns is PAGE_STALE, not a sentence.
- The content script then refreshes what it needs and asks once more by itself, after a short pause, before anything appears on screen. Only if the second answer is stale too does a card appear, and that card's button says "Reload the page" and reloads it.
- The three real ways this fires are each covered: a long idle tab (the automatic retry), navigating between videos (the same retry), and an extension reload or update while the tab stays open, which now says "SaveZone was reloaded, this tab is still running the previous copy" and offers the same reload, instead of claiming the engine is not running.
- The raw reply cannot reach a card any more: every engine failure goes through one mapper that turns a code into a sentence and a raw body into nothing. The audit covered the formats table, the link panel, the playlist toast, the session save path, the caption bar and the console line, and a test fails if a raw detail is printed again.

# Engine offline means engine offline 1.1.0, 12 December 2026

- The popup no longer answers "The local engine did not answer in time (/link/formats?url=...)". A request that fails now asks the engine which of two things happened, with a 1.5 second ping: nothing is listening, or the engine is there and the site is slow. The first says the engine is not running and names START_SaveZone.cmd; the second says the site is taking too long. Neither shows a request path, in any panel.
- A bar under the header carries the fix instead of a question: the sentence, a "Start the engine" button that asks the native host to run START_SaveZone.cmd, and a "Where is it?" button that opens the setup guide. If the start fails, the bar says what to run by hand and opens the guide.
- The two strings that asked "Is it running?" now tell him what to do, in both languages, and the in-page overlay on YouTube names the script too.
- The advanced formats page had its own copy of the same problem and now uses the same rule.
- Checked in a real browser at last, headless Chrome against the built popup: the bar renders in English and in Arabic, right to left, with the file name kept in reading order by a bidi isolate.

# Every failure says something, and the small traps are gone 1.1.0, 12 December 2026

Worked through the problem list one row at a time. The version stays 1.1.0.

- Failures now have their own names and their own sentences: a DRM-protected video, an age-restricted one, a live stream, a page with no media, a private playlist, a missing ffmpeg, a site that is rate-limiting, and an expired session (which is not the same problem as a browser that was never signed in, and is not fixed the same way). Each one is a code from the engine and a sentence in both languages, tested.
- Cookies for any site, not only YouTube. When the pasted link belongs to another site, the popup asks the browser for that site's cookies before downloading, and the engine merges them into the same file instead of overwriting it. YouTube's cookies survive a SoundCloud refresh, and the reverse. Tested both ways.
- A second click on the same download no longer downloads it twice and renames the first file: the engine returns the download already running and the popup says so. Tested for the same format, a different format, and a finished download.
- A YouTube mix (playlist id starting with RD) is capped at 25 items unless a range is asked for, because a mix never ends. The popup says how many will download. Tested.
- A 429 is now a "wait", not a "failed": the engine pauses 20 seconds and tries once more, and says so in the card while it waits.
- "Best audio" asks for m4a first, so the file plays in any player; opus stays as the fallback for videos that have nothing else. Tested at the selector.
- The batch card says which item it is on (12/182), how long is left, and why it is slow (five seconds between videos). A finished batch says what was skipped and what failed, not only how many worked.
- A failed download has a copy button that puts the diagnostic line on the clipboard, so a bug report carries the real text instead of a screenshot.
- The engine says whether ffmpeg is present on /ping, and a start attempt on a port already held by another program now says which port and what to do. If the program holding it is SaveZone itself, the second start says it is already running and exits cleanly.
- Fifteen new strings, English and Arabic, and a test that fails if any failure code loses its sentence in either language.

# Cookies from the browser itself, and no raw yt-dlp text 1.1.0, 12 December 2026

- Numbering: unchanged at 1.1.0, here and in the upstream branch. Changes to this build do not bump the number; the README says so too.

- One button, no files: Settings has "Use my browser session". It asks chrome.cookies for this browser's YouTube cookies, hands them to the engine, and the engine writes the Netscape file yt-dlp understands into its own private folder (mode 0600, never logged). Nobody opens an encrypted cookie database and nobody exports anything, which is exactly where the Chrome app-bound-encryption error came from. The cookies refresh quietly every time the popup opens, and Stop clears them.
- If this browser is not signed in to YouTube, the popup says so once, names it, and offers a button that opens the YouTube sign-in page. No guessing.
- The bot check is explained, not echoed: YouTube is asking to confirm the session, press "Use my browser session", try again. The raw yt-dlp line, its --cookies flags and its wiki links never reach the popup, on any path: formats, downloads, links, playlists.
- A YouTube failure with no plain sentence is cleaned before it is shown: no ERROR prefix, no "[extractor] id:", no URL, no flag hint. Known cases keep their sentence, and a 404 now reads "The site says that link does not exist (HTTP 404). Check the link."
- Client fallback: every YouTube extraction and download walks a chain of clients that need no PO Token (yt-dlp's default, android_vr, tv, web_safari, web_embedded), remembers the one that worked, and only reports a failure when all of them fail. This does not beat an IP-level bot check, which is measured below, but it does fix a throttled client, a missing format list and a 403.
- Batches of YouTube items pause five seconds between items, because that is what yt-dlp recommends and a burst is what produces a check.
- The playlist banner: a playlist page reached by in-page navigation is handled as a playlist, because the popup now asks the content script for the page's live address. A page that really has nothing says to open a video or a playlist, or paste a link.
- Tested end to end through the engine on this machine, not only unit tests: a SoundCloud link produced a real 4.3 MB file in 16 seconds; a broken link produced a readable sentence; YouTube produced the session code on both the video and the audio path, before and after a cookie file was present, because this machine's connection is refused by YouTube regardless of client. Details in the delivery note.
- Verification: 388 pytest and 13 node suites pass on this tree.

# The notification sounds come out, kept for tomorrow 1.9.19, 12 December 2026

- Removed at his request ("remove the three sounds, remind me tomorrow at 10"): the panel tone, the picker tone, the download chime and the failure tone, plus everything that existed only to feed them - the Notification sounds switch in Settings, the sound-failure hint, the offscreen tone branch, the TEST_TONE and WATCH_DOWNLOADS messages, the background download watch and its state, and the engine's GET /downloads/watch long-poll.
- Nothing was thrown away. The whole feature is parked in `sounds/`, unwired, with a README that lists every piece and the ten steps that put it back: tones.js (the generator), the popup block, the popup.html markup, the background branches and watch loop, the offscreen branch, the engine endpoint, and the three test suites that covered them. The i18n strings were left in place, unused.
- A new guard, tests/test_sounds_off.js, asserts that nothing in the live build plays a tone any more and that every parked file is still in `sounds/` with its checklist. Putting the sounds back is then a deliberate change, not an accident.
- Everything from 1.9.14 to 1.9.18 is untouched: the playback fix that stopped depending on one YouTube client, the self-updating yt-dlp with rollback, the version choice that fits the Python, the retry policy, the bounded caches, every chrome call behind one guard, and the stale-downloader reporting.
- Verification: 367 pytest and 13 node suites pass on this tree (the twelve from 1.9.18 plus the new sounds-off guard; the three sound suites now live in sounds/ and are not collected).

# A tone when the panel opens, and the sound that never played 1.9.18, 12 December 2026

- The panel opening has its own note (user request, Telegram 98969876): one low, soft note (520 Hz) when the popup opens, lower than the picker's 660 Hz, so the three sounds stay distinguishable - panel, picker, download finished.
- One tone per open: the popup is a fresh document each time, so a flag in the script is the whole dedupe. Opening the panel cannot fire the picker tone (that one still needs the format list to open) and cannot replay the completion chime.
- A plain popup open no longer replays a completion: the background now starts a watch either "fresh" (a download was just started, which keeps the one-minute lookback so a download that finished while the popup was closing still chimes) or plain (the panel merely opening, which starts at now and marks everything already finished as announced). Before this, opening the popup within a minute of a completion chimed again.
- Why 1.9.16 was silent, in full: popup.html never loaded tones.js, and the picker call was guarded, so it did nothing at all - no sound and no error. Fixed in 1.9.17 by loading the script. Two further faults went with it: the tone peaked at 6% (now 35%), and the completion tone used an AudioContext inside the offscreen document, which Chrome leaves suspended in a page nobody has clicked; both call sites now play a generated WAV through a media element, which is the playback this extension already relies on for audio without a gesture.
- A sound that cannot play now says why: the offscreen document reports the reason, the background keeps it, and the popup shows one line under the switch. Switching Notification sounds on plays a sample through the same background-and-offscreen path as the download chime.
- All three tones go through tones.js and the one notificationSounds setting: switching sounds off silences the panel note, the picker note and the completion chime.
- Verification: 367 pytest and 12 node suites pass. tests/test_tones.js now parses the generated WAV for all three tones and asserts the panel note is lower and shorter than the completion tone, and tests/test_download_watch.js proves a plain popup open does not replay a completion while a watch started with a new download still chimes for one that finished in the last minute. NOT tested: real audio output on his machine.

# Download chime and a picker tone 1.9.16, 11 December 2026

- Sounds on the two moments he asked for (user request, Telegram 98969876): a quiet chime when a download finishes, and a short note when the format list opens. Both are generated with Web Audio (tones.js) - two sine notes with a fast decay at 6% volume - so there is no audio file to ship, nothing to keep in sync and no extra download.
- The completion chime does not depend on the popup being open. A download outlives the popup and a service worker sleeps between events, so the background holds a long-poll open on a new engine endpoint, GET /downloads/watch?since=&timeout=25. The pending request keeps the worker awake and the engine answers the moment a download reaches a terminal state, with the list of downloads that finished after the caller's watermark plus how many are still active. The background plays the tone from the offscreen document, which is where audio already lives, so it sounds with no YouTube tab and no popup open. If the worker is ever torn down mid-watch, the next message of any kind resumes the watch (resumeDownloadWatchIfNeeded), and the popup asks for a watch whenever it starts polling.
- One tone per download, ever: the background keeps the ids it has already announced in szDownloadWatch (last 50) and skips them. The watermark moves forward with every answer, so the same completion cannot be reported twice, and a hot loop is impossible: an empty window costs one timeout. A watch gives up after two hours, and it stops after two quiet polls in a row - two, because a download started a second ago may not be listed by the engine yet.
- History never rings: starting a watch marks everything that finished more than a minute earlier as already announced, so opening the popup does not replay old completions. The last minute is deliberately included so a download that finished while the popup was closing still chimes.
- Failures are not silent and not confused with success: a download that ends in error plays a lower, falling tone instead of the rising one.
- The switch: Settings -> Notification sounds, saved in chrome.storage.local as notificationSounds, on by default. The popup reads it before the picker tone, the background before the completion tone, and turning it back on plays a sample so the switch is audible.
- Both tone sites are guarded: no AudioContext (an old browser) returns false instead of throwing, a missing offscreen document cannot turn a chime into an error card, and the popup's tone is wrapped so a missing tones.js is silent, not fatal.
- Verification: 367 pytest (4 new in tests/test_download_watch.py) and 12 node suites (tests/test_tones.js and tests/test_download_watch.js are new; the second runs the real background worker in a sandbox and proves one chime for one download reported on every poll, the error tone once, silence when the setting is off, and that an active download keeps the watch alive). The endpoint was also exercised live: /downloads/watch held the request for the full timeout and answered with the watermark. NOT tested: a real download finishing on Windows with the popup closed, and real audio output.

# Self-updating downloader, and the whole failure class closed 1.9.15, 11 December 2026

- The downloader keeps itself current (user request, Telegram 98969876): "make the tool update the audio downloader whenever there is an update". A new module, engine_updates.py, asks PyPI for the newest release once at startup and then daily, in a daemon thread so the first request is never delayed. Before installing it copies the working yt_dlp package to %APPDATA%\SaveZone\ytdlp_backup\<version>, installs the new one with pip in a subprocess, then proves it imports and reports the version it claims. If either step fails it puts the saved copy back over the installed package (no network needed) and logs it. The new release only takes effect on the next engine start, which the popup says in the footer ("restart to finish the update"). Every step - check, backup, install, verify, update, rollback - is appended to engine_updates.log next to the settings file.
- The downloader that cannot be replaced is the case that matters: if the installed yt_dlp will not even import, server.py restores the saved copy and imports again before giving up, so a bad release cannot brick the engine. And if every client fails to extract a video within 7 days of an auto-update, the engine treats the update as the suspect, rolls back, says so in the error text ("yt-dlp 2026.10.26 restored; restart the engine to use it"), and does it once, not on every video.
- Only a release this Python can install is chosen: PyPI's newest yt-dlp needs 3.11+, and the old code asked for it on 3.10 and got "requires a different python version" every day. The updater now reads Requires-Python and falls back to the newest release that matches the interpreter. Found by running the updater for real against PyPI, not by reading the code.
- A rollback could not restore anything on a system site-packages: it deleted the package directory first (which failed silently on a read-only location) and then failed with "File exists". It now copies over the directory in place.
- Retries no longer hide the real error: extract_link_info retried any failure, so a dead, private or unsupported link was requested twice and the second copy of the same error replaced the first. It now retries only failures that a second attempt can plausibly fix, and anything unrecognised still gets its one retry.
- Nothing grows for the life of the process: the resolved-stream cache and the playlist-info cache were never pruned. Both now drop expired entries and are capped (64 and 8), under their existing locks.
- Every chrome call in a content script is behind a guard: 1.9.14 fixed the storage reads, and this build finishes the sweep - the captions, theme and floating-player reads, the storage remove, both listener registrations (safeAddListener) and the lastError read in the engine-fetch callback all go through one place. remote_audio.js gets the same treatment for its listener and its sendMessage callback. The background worker's session-state reads and writes are wrapped so a storage failure during shutdown cannot kill the message handler that awaited it, and its usage-history write now reports its failure instead of leaving an unhandled rejection.
- A missing runtime is no longer read as "the request failed": the old guard turned a live response into an error when chrome.runtime.id was absent. lastError is now read through one helper that returns null when there is nothing to read.
- Playlist downloads have a last resort: the audio selector was "bestaudio[ext=m4a]/bestaudio", so an item with neither m4a nor opus failed the whole item with "Requested format is not available". It is now ".../best", and the video side keeps "best" with a "bestvideo+bestaudio" fallback. The selector is a named function (batch_format_selector) so a test can hold it.
- Things that go stale now say so: /ping reports the downloader's age and whether it is stale, the popup prints "update needed" in the footer when it is, and the check is suppressed when nothing newer can be installed on this Python.
- Tests: 363 pytest (24 new: tests/test_engine_resilience.py and tests/test_engine_updates.py) and 10 node suites (tests/test_context_guards.js is new) pass. The updater was also run against the real PyPI and the real pip: it found 2026.12.6, backed up 2026.10.21, refused the release on this Python 3.10 for its Requires-Python, restored the working copy and logged every step; after the fix it resolves 2026.10.21 as the newest compatible release and leaves the install alone.
- NOT tested here: real Windows, real Brave, real YouTube from his network, and a real successful yt-dlp upgrade on Python 3.11+ (this machine is 3.10, where the newest release cannot be installed). The install, verify and rollback paths are proven against a fake pip and a fake PyPI, and the two live failures above were real.

# Audio for every video, and a quiet console after a reload 1.9.14, 11 December 2026

- Playback failed on every video (user report, Telegram 98969876, screenshot of Brave's extension Errors page): /stream answered 400 {"detail":"No audio format found for this video"} on every video he tried. Cause: playback resolution pinned yt-dlp to the android client and treated "extraction succeeded" as "this video is playable". The android client is no longer dependable: it answers with storyboards alone, or with SABR entries that carry no URL, and sometimes refuses the video outright with a bot check. Nothing in that list carries audio, select_audio_format returned nothing, and the endpoint answered 400. Measured here with yt-dlp 2026.10.21: player_client=android,web returns 5 formats for dQw4w9WgXcQ (four storyboards plus format 18) while the default clients return 48 including 139/140/249/250/251 audio-only, and four of five other videos failed to extract at all under the android pin. Fix: PLAYBACK_CLIENT_ATTEMPTS is walked in order (android+web, yt-dlp's own defaults, tv+web_safari, ios+mweb) and an extraction is accepted only when it yields a playable audio format; a client-shaped failure (format selection, bot check, "not available on this app") moves to the next client, while a video that is really gone still fails once with yt-dlp's own message. As a last resort yt-dlp resolves one stream itself (bestaudio/best) and that entry is used, so a video whose format list never shows a playable entry still plays; an m3u8 answer is rejected because a playlist is not a media file.
- The 400 now says what happened: NoPlayableAudioError reports the clients tried and the last yt-dlp error ("No audio format found for this video. yt-dlp said: ..."), so the popup and the console carry a reason instead of a bare sentence. The old test that asserted the exact bare string now asserts the prefix and that every client was tried.
- "Extension context invalidated" at content.js:946 (same screenshot): restoreRTL called chrome.storage.local.get, which throws once the extension is reloaded or updated while the tab stays open, and the guard sat inside the callback, after the throw. Fix: safeStorageGet() checks the context before the call and catches around it; every content-script storage read goes through it (restoreRTL, restoreFocusMode, applyFocusStyles, restoreAutoplay, the load-time settings read, the autoplay read after a stream loads, the per-navigation preferences read), and the message listener is registered only while a context exists. A stale content script now goes quiet instead of throwing; refreshing the page still replaces it.
- The doubled 400 in the console: fetchStreamUrl retried the engine for any "format" detail, including "No audio format found", so the same request ran twice. player_support.isRetryableFormatDetail() now limits that retry to a requested format the video does not offer.
- yt-dlp pin: requirements-windows.txt pinned 2026.10.26 for Python 3.11+ while the current release is 2026.12.6. YouTube breaks the extractor often and that pin is what a Windows setup installs, so it is bumped (hashes taken from PyPI); windows.ps1 reinstalls when the requirements hash changes.
- Verification: 336 pytest tests pass, 7 of them new in tests/test_stream_format_fallback.py, all 9 node suites pass, the extension rebuilds from the root files. The patched engine was also run for real: /ping reports 1.9.14-windows with yt-dlp 2026.10.21, /stream/dQw4w9WgXcQ answers 200 with format 18, and /audio returns a 206 range response with real media bytes. NOT tested: real Windows, real Brave, real YouTube from his network, and the exact video from his screenshot (the URL in it reads lIs1tf6PMc, ten characters, so the screenshot cut it off).
> Numbering: the version stays 1.1.0, in this build and in the upstream branch. Changes do not bump it.

# One player per tab, play() promises, floating player and format fallback 1.9.13, 7 December 2026

- Console error (user report, Telegram 74974874): "Uncaught (in promise) AbortError: The play() request was interrupted by a call to pause()". Cause: content.js called play() in several places without handling the promise it returns (and in one place with a bare catch that hid every error). Fix: a new content-script helper, player_support.js, sequences every play and pause. A play() promise that a newer play, pause or load has overtaken is reported as superseded, an AbortError with no newer command is logged as aborted, an autoplay refusal as blocked, and real failures (NotSupportedError, TypeError, a synchronous throw) still reject so the caller refetches the stream. Every play() and pause() call in content.js now goes through it.
- Two streams at once (user report, same message): with audio playing he left the YouTube page, came back, the page reloaded, and the old audio kept playing; downloading the same audio again played both. Cause: playback runs in the extension's offscreen document, which outlives the page. A reload built a new player with a new id while the previous element kept streaming, and nothing destroyed it: the background already had destroyTabAudio() but only called it when a tab closed. Fix: a tab's audio is now destroyed on a document load (tabs.onUpdated, status=loading), on a pagehide/beforeunload reset from the content script, when a fresh content script starts, when the tab closes, and a new source for a tab always replaces that tab's previous element. Other tabs keep playing, so multi-tab playback is unchanged.
- Floating player anchoring (user report): the mini player is fixed at the bottom right and moved by a saved translate, so a smaller window, a higher page zoom or entering fullscreen pushed it off-screen. It now saves its place relative to the window (a fraction of width and height, still reading the old x/y values), clamps itself fully inside the window after a drag, a resize, a zoom change and a fullscreen change, and moves into the fullscreen element so it stays visible there.
- Format fallback (user report, Telegram 74985422): /stream answered 400 "Requested format is not available" on some videos. Cause: the engine let yt-dlp do its own format selection during metadata extraction; with the pinned android client some videos offer only formats the default selector rejects, so extraction failed before SaveZone could choose from the list. Fix: extraction now asks yt-dlp for every format (format="all") and picks the format itself, retries once without the android pin if a video still trips selection, and the page recognises a yt-dlp format error, asks once more with the engine's own choice, and otherwise shows "This video does not offer the selected audio format" instead of a raw 400.
- Engine: the stream relay is now a module-level generator (server._relay_upstream), so the upstream CDN connection is closed when the browser disconnects and a test can prove it.
- Runtime error sweep (user request, Telegram 75002211). Four things were actually broken and are fixed: (a) the engine handed yt-dlp's own English text to the popup ("ERROR: [youtube] X: Video unavailable"); every known class now gets one plain sentence (unavailable, private, age-restricted, region-locked, members-only, no format, no audio track, disk full, no permission, name too long, unsupported link, unreachable site, timeout, HTTP 403, HTTP 429) and anything unrecognised loses the "ERROR: [extractor] id:" wrapper, on /formats and /stream alike. (b) A popup request to a hung engine waited forever with nothing on screen; apiFetch now gives up after 60 s and says so, and a non-2xx or non-JSON answer reaches the caller as an error carrying the engine's reason (the formats panel used to show "Failed to fetch formats" whatever happened). (c) Settings writes in the popup (20 sites) and the content script (6 sites) were unguarded promises: a full profile or a reloaded extension produced an uncaught error in the console; they now go through one guarded helper that warns once. (d) The popup's initialisation is wrapped, so if its markup and script ever drift it says "engine offline" instead of opening blank.
- Also exercised and already handled before this build, now pinned by tests: a tab closing mid-command, a tab with no content script, the engine down or answering 500 through ENGINE_FETCH, the native host refusing to connect, a message type nobody handles, one listener per event, the native host's malformed / oversized / truncated frames, an unknown command, a broken pipe, a failed supervisor launch, an unwritable save folder, a save folder that is a file, an Arabic folder with spaces, name collisions, a path-traversal filename, missing auth, cancel / pause / resume of a download that no longer exists, two downloads at once, a cancel before the download starts, a full disk, a save folder changed between downloads, and the download history cap.
- Two layout faults found by rendering the Arabic popup at its real 300px width: the engine-offline label ("المحرك غير متصل") wrapped onto the brand name in the header and now takes its own line under it, and a long toast message ran off both edges of the popup (white-space: nowrap) and now wraps inside it.
- Language toggle label (user request, Telegram 75121099): the header button showed the Arabic letter "ع" while the popup was in English. It now shows the code of the language a tap switches to - AR in the English popup, EN in the Arabic one - with the same button, size and styling, and its tooltip and accessible name say what the tap does ("Switch to Arabic (AR)" / "التبديل إلى الإنجليزية (EN)").
- Verification: 335 pytest tests pass (56 new), all 9 node suites pass, the extension rebuilds cleanly and matches the root files. The single-player rule and the play() sequencing are proven by replaying the real sequence (play, leave, return, reload, start the same audio again, second tab, tab close) against the real background, offscreen and content-script code; removing either fix makes that test fail. The format fallback and the engine error text are proven against a stubbed yt-dlp: the video in the report (BNymYygdPZM) is unavailable from this machine, so it could not be reproduced live. NOT tested here: real Windows, real Brave, real YouTube playback, a real download from a real site, the floating player on a real screen, and YouTube layout changes inside the page (the content script's DOM paths other than the player are not exercised by these tests).

# Volume and transport buttons from another tab 1.9.12, 7 December 2026

- User report (Telegram 70611769, screenshot): with a different site open in the browser (edraak.org), the volume slider in the SaveZone popup did nothing; he had to switch to the YouTube tab first.
- Cause: the popup only ever talked to the tab it was opened on. Volume, speed and the toggle went through sendToActiveTab(), which quietly dropped the message unless the active tab was YouTube, and play/pause, skip, seek and the player toggle messaged that tab directly, where no content script exists on another site.
- Fix: a new sendToPlayer() keeps the direct path when the popup is open on YouTube and otherwise hands the command to the background (PLAYER_COMMAND). The background already tracks every tab that is playing (activeAudioTabs) and now delivers the command there: volume and speed to every tracked player tab (they are saved preferences), the rest to the tab that is playing, with the active YouTube tab and then any open YouTube tab as fallbacks. Junk payloads are ignored instead of broadcast.
- Verification: 279 pytest tests pass (1 new, running the new tests/test_player_routing.js under pytest), the 5 node suites pass, the extension rebuilds cleanly. NOT tested: real Windows or Brave, and no real YouTube playback - the routing is verified against a stubbed chrome API only.

# Redirect-proof adult block, plain error text and small fixes 1.9.11, 7 December 2026

- Adult block, second layer (user request, Telegram 70512571): a short link whose redirect the engine cannot follow (unreachable or slow shortener, JavaScript or meta-refresh hop) used to reach yt-dlp unresolved, and yt-dlp followed it itself. The check now also runs on the page URL yt-dlp reports (webpage_url / original_url) with the same host rules, in /link/formats and in the download match_filter, so an adult result is refused even when the extractor is the generic one. The internal 403 code is still ADULT_BLOCKED.
- The block no longer announces itself, as requested: the popup shows "حدث خطأ، حاول مرة أخرى." / "Something went wrong. Please try again.", and a blocked download reports "Download failed. Please try again." instead of the internal code.
- Arabic UI gaps: the "Audio" sub-tab in the download panel and both advanced sub-tabs ("Video", "Audio") had no data-i18n attribute and stayed English; the save-folder editor's "Cancel" button had none either. Fixed.
- i18n cleanup: range_today / range_yesterday / range_24h were defined twice per language and the two Arabic 24-hour strings disagreed (٢٤ vs 24). The duplicates are gone.
- Manifest: dropped the unused "downloads" permission (nothing calls chrome.downloads), so Brave/Chrome no longer shows the downloads warning for this extension.
- FIRST_RUN_Brave.cmd: the second Python probe was "if not defined PYOK python -c ... && set PYOK=1", and cmd applies && outside the if, so PYOK could be set with Python missing and the "install Python" text was skipped. It is now two plain lines (no &&, no parentheses, no labels), so the probe only counts when it actually succeeded.
- The engine version line in the Arabic popup is wrapped in <bdi>, so the Latin version no longer reorders inside the Arabic sentence.
- Verification: 278 pytest tests pass (9 new), node checks pass, the extension rebuilds cleanly, the Arabic popup was rendered headlessly with the new message. NOT tested: real Windows or Brave. The .cmd change was not executed (no Windows here). native_host.bat was left on python.exe on purpose: the console flash, if any, comes from cmd.exe hosting the .bat, so pythonw would not remove it and would only add an untested path.

# Adult-site block and runtime setup fix 1.9.10, 6 December 2026

- Adult-site block (user request, Telegram 70069629): the "download from a link" box could fetch from adult sites, and he wants them blocked completely. The block lives in the engine (server.py), so the popup cannot skip it. /link/formats and /link/start now refuse three things: a known adult domain (92 of them, matched on the host and any subdomain, including the mirrors yt-dlp knows: xhamster.desi/.one, xhday.com, xhms.pro, xhvid.com, xvideos.es, pornhub.net/.org/premium, the txxx.tube family), an adult host name (whole labels like "sex", plus brand tokens like "porn", "xhamster", "onlyfans", "chaturbate"), and anything yt-dlp reports as adult (age_limit 18 or one of 48 adult extractor keys). The URL is checked before and after the redirect resolver, and link downloads also carry a yt-dlp match_filter, so a mirror that slips past the URL check fails at extraction instead of downloading. The popup shows the Arabic message "المواقع الإباحية محظورة في SaveZone." (English: "Adult sites are blocked in SaveZone.").
- Runtime setup fix (user's friend on COMPUMARTS, SETUP failing with "...\runtime\Scripts\python.exe: No module named pip"): Setup-Runtime only built the venv when runtime\Scripts\python.exe was missing, so a half-made venv, or one whose pip never installed, was reused and every "python -m pip" call failed. Setup now checks pip, runs ensurepip, rebuilds the runtime folder when that fails, and stops with a clear message telling him to install the full python.org Python 3.11+ (not the Microsoft Store build).
- Verification: 269 pytest tests pass (16 of them new, covering the block: subdomains, mirrors, keyword hosts, redirect-to-adult, age_limit, adult extractor, /link/start, and clean links still working); node checks pass; the extension rebuilds cleanly. NOT tested: real Windows/Brave. The Arabic message was checked in the i18n data and the popup mapping, not rendered in a real popup, and no adult download was attempted end to end. Known gaps: a brand-new adult site with a neutral hostname and no age_limit can still pass through the generic extractor; an adult embed on a clean page can pass; shorteners that jump by JavaScript or meta refresh are not followed by the redirect resolver. Host-keyword matching is deliberately broad, so an innocent host carrying a brand token (xxxlutz.at) would also be blocked.

# True RTL sliders and progress bar in Arabic 1.9.9, 2 December 2026

- Follow-up to 1.9.8 (user request, Telegram 51272277): he wants true RTL in Arabic - volume fills from the RIGHT and increases toward the left, and everything in the player follows Arabic direction - not sliders forced to LTR.
- Volume sliders (floating player + popup) and the opacity slider now use the native RTL direction: in Arabic the minimum is on the right and dragging left increases, matching the rest of the UI. The custom fill gradients flip with the language via [dir="rtl"] rules (to left in Arabic, to right in English).
- The progress bar is RTL-true too: the fill anchors with inset:0 so it grows from the right in Arabic and from the left in English; the thumb is positioned with the logical inset-inline-start; click-to-seek reads the page direction and maps the click fraction accordingly.
- Verification: 253 pytest tests pass; node checks pass; headless renders from the real built source: Arabic player at 30% volume / 40% progress fills from the RIGHT; English player fills from the LEFT. NOT tested: real Windows/Brave.

# Volume slider + progress bar direction fix in Arabic 1.9.8, 2 December 2026

- User report (Telegram 51241234): the volume slider worked reversed in Arabic mode. Root cause: under dir="rtl", browsers flip input[type=range] so min sits on the right, and the player's custom progress fill used inset:0, which in RTL anchors it to the right edge, so the seek bar filled right-to-left too. Both controls contradicted their LTR-coded JS math.
- Fix (CSS only): direction: ltr on the volume sliders (floating player and the popup's volume slider) and the player-opacity slider in settings; the progress fill is now anchored explicitly top/left instead of inset:0. Seeking by click already used physical pixel math, so it is correct in both languages.
- Verification: 253 pytest tests pass; node checks pass; the Arabic player was rendered headlessly from the real built source with volume at 30% and progress at 40%: the volume fill covers the LEFT 30% (thumb just right of it) and the progress fill hugs the LEFT edge, i.e. both behave left-to-right in Arabic. NOT tested: real Windows/Brave.

# Folder picker forced to the foreground 1.9.7, 2 December 2026

- Cause of the "Browse" complaint (user report, Telegram 51140213/51153763): on Windows the folder dialog's owner window was a 1x1 form parked at (-2000, -2000), off-screen. The picker centers over its owner, so it could open off the visible desktop or buried behind other windows; the engine process also has no foreground rights, so Windows never raised it. It looked like nothing happened.
- The PowerShell picker now uses an invisible (Opacity=0) 1x1 topmost owner centered on the screen, and a small C# helper (AllowSetForegroundWindow + AttachThreadInput to the current foreground thread + BringWindowToTop + SetForegroundWindow) forces the dialog to the front and gives it focus. The dialog centers over the on-screen owner, so it opens centered, topmost and focused.
- The popup already shows a "Choose a folder in the window that opened" hint while the dialog is open (added in 1.9.6); the wording dropped the "it may be behind the browser" hedge in both languages.
- Verification: 253 pytest tests pass (new test asserts the picker script keeps the foreground machinery and never parks the owner off-screen); node checks pass. NOT tested: the real dialog on Windows (no Windows machine in the sandbox) - the z-order fix follows the standard Win32 approach but should be confirmed on his PC.

# Full Arabic coverage audit 1.9.6, 2 December 2026

- Complete Arabic-mode audit (user request, Telegram 51085513): every remaining hardcoded English string in the popup, the advanced download manager page, and the floating player now goes through i18n.js with full Arabic translations. That covers: the advanced table column headers (Quality/FPS/Audio/Codec/Size/Container) in both the popup and the advanced page, the "best audio" merge dropdown and "Merged" badge, the Basic tab group titles (Video / Audio Only) and table headers, all toasts and errors (downloads, folders, engine, copy-link, playlist), all confirm dialogs (file-exists, clear settings, reset stats, cancel batch, playlist download), the stats range labels (Today / Last 7 Days / …), the "N videos" counts, the footer engine label, and the floating player's static UI (Quality/Speed/Low/Medium/High, titles). The advanced page and player now load i18n.js and apply the saved language (RTL included) on open.
- ~85 new keys in i18n.js, each with EN + AR; Arabic strings written in natural Egyptian-flavored Modern Standard Arabic consistent with the 1.9.3 tables. File-exists and playlist dialogs use {name}/{new}/{count}/{quality} placeholders filled at runtime.
- Verification: 252 pytest tests pass; node checks pass, including an extended i18n test (checks every 1.9.6 key exists in both languages, every szT key used in popup.js/advanced.js exists in both languages, core AR strings contain Arabic, and advanced.html/player.html are wired for i18n). Rendered headlessly from the real built source in AR and EN: link-mode advanced table, advanced download manager page, floating player. NOT tested: the real extension in a browser (sandbox Chrome refuses --load-extension) and real Windows/Brave. Content from yt-dlp (video titles, quality labels like "1080p", codec names, error text returned by the engine) stays in its original language by nature; the UI chrome around it is translated.

# Footer credits fix 1.9.5, 2 December 2026

- Fixed the popup footer showing only "Enhanced by" with no name and no links (user screenshot, Telegram 50670898): the footer container carried data-i18n="enhanced_by", and the i18n apply step sets textContent, which wiped the LinkedIn/GitHub/author links and the engine-version label on every open (both languages, 1.9.3-1.9.4). The labels are now spans with data-i18n, so translation touches the label text only and the links always render. No string changes.
- Verification: 252 pytest tests pass; node checks pass; footer rendered headlessly from the real built source in EN and AR showing the name, both links, and the author line. NOT tested: the real extension popup in a browser (sandbox Chrome refuses --load-extension) and real Windows/Brave.

# Advanced download for external links + Islam's license 1.9.4, 2 December 2026

- The link card (any yt-dlp-supported external link, not only YouTube) now has the same Advanced tab as YouTube videos: the full per-format table (ID, quality, FPS, codec, size, container), audio-merge dropdown for video-only formats, and sortable columns. Downloads from that table go through /link/start with the link URL (merged ids like "id+bestaudio" supported), exactly like YouTube advanced mode. (user request, Telegram 50551381)
- The popup footer credit now also links Islam's GitHub (https://github.com/islam-tarek-Acc) next to his LinkedIn.
- LICENSE: added a "SaveZone Enhanced License" header covering Islam Tareq's modifications and new code (all rights reserved, his copyright, his links). The original MIT license text of the upstream project (Abdelrahman Zaki) is preserved verbatim below it, as MIT requires.
- Implementation: popup.js link mode no longer hides the Advanced tab, feeds the link's full format data (video_formats_all/audio_formats_all, already returned by /link/formats) to the advanced table, and the table's download button sends DOWNLOAD_LINK with the page URL in link mode. No server change was needed: /link/formats already returns the full format list and /link/start already accepts merged format ids.
- Verification: full pytest suite + node checks pass; the popup was rendered headlessly from the real source showing the Advanced tab visible in link mode in both English and Arabic. NOT tested: the real extension popup in a browser (sandbox Chrome refuses --load-extension) and real Windows/Brave.

# Arabic UI language 1.9.3, 2 December 2026

- The extension popup now speaks Arabic: a language toggle (ع/EN) in the header switches every static string in the popup (link card, download panel, settings, history/stats, setup guide, dialogs) plus the link card's dynamic messages (errors, the outdated-engine warning, panel titles). In Arabic the whole popup flips to RTL (dir="rtl" on the document, right-aligned text, URL/date inputs stay LTR). The choice is saved (chrome.storage.local "sz_ui_lang") and reapplied on every open. English is the default and the fallback for any untranslated string.
- Implementation: new i18n.js (string tables + szApplyLang/szT helpers, loaded before popup.js); popup.html strings carry data-i18n / data-i18n-ph / data-i18n-title / data-i18n-html attributes; popup.css gains an RTL block.
- Verification: 252 pytest tests pass; node checks pass (filename, transport, link routing, plus a new i18n test that applies Arabic to a DOM snapshot of the real popup.html and asserts translated RTL output and English fallback); extension rebuilds cleanly with i18n.js included; the popup was rendered headlessly from the real source (Chrome headless screenshot of popup.html + i18n.js) in both languages for visual review. NOT tested: the real extension popup in a browser (the sandbox Chrome refuses --load-extension), the floating player and advanced page (still English only), and real Windows/Brave.

# Outdated-engine detection + engine version in the popup 1.9.2, 2 December 2026

- Real cause of the second "Not Found" report (user on 1.9.1, link https://lnkd.in/p/en6C-7kY): the running engine was still the old pre-1.9.0 build, which has no /link/formats route. FastAPI answers a missing route with HTTP 404 {"detail":"Not Found"}, and the popup printed that bare text in red. Reproduced exactly: the 1.8.x engine answers /link/formats with 404 "Not Found" and /ping with "version":"1.3.1-windows". The extension was 1.9.x but the engine process was never restarted from the new folder.
- The popup now detects this case: a 404 "Not Found" from /link/formats pings the engine and shows "Your SaveZone engine is outdated (running: X). Stop it (STOP_SaveZone.cmd), then start it again from the new SaveZone folder and retry." instead of the bare "Not Found".
- The popup footer now shows the running engine's version plus its yt-dlp version ("Engine 1.9.2-windows · yt-dlp 2026.10.21") read from /ping, so a stale engine or a wrong yt-dlp build after an upgrade is visible at a glance. The engine's /ping version now tracks the release version (was a static "1.3.1-windows").
- Verification: the new engine serves both of the user's links correctly (link 1: 3 mp4 formats and a real 91-second ffprobe-verified download; link 2: 2 mp4 formats, 524/725 kbps). If his engine shows "Engine 1.9.2-windows" in the footer and a link still fails, the remaining suspect is his network/IP: LinkedIn guest access is IP-dependent and rate-limited by LinkedIn itself.

# Link card fixes 1.9.1, 2 December 2026

- The link card failed on a LinkedIn lnkd.in short link (user report, "Not Found" in the panel). Three real causes found by reproducing against yt-dlp 2026.10.21: (1) shortener hops make extraction flakier - the resolved canonical LinkedIn post URL extracts cleanly (3 mp4 formats, no login needed for this public post) while the same link through the lnkd.in hop intermittently raised "Unable to extract video"; (2) transient LinkedIn guest-page failures bubbled up raw with no retry; (3) LinkedIn serves progressive mp4s with BOTH codecs marked unknown, and the format collector only kept formats with a known video or audio codec - so even a successful extraction showed zero qualities ("No downloadable formats").
- The engine now unwraps short links itself (up to 5 redirect hops, no cookies, browser UA, never downloads a body) and hands the canonical URL to yt-dlp, in both /link/formats and /link/start. Extraction gets one automatic retry on failure. Error text shown in the panel is cleaned (the "ERROR:" prefix is stripped). The format collector now keeps unknown-codec streams classified by their container (mp4/mov/webm/... as muxed video labeled by bitrate, mp3/m4a/wav/... as audio).
- Verification: 252 pytest tests pass (13 link tests incl. redirect unwrapping, retry-then-succeed, unknown-codec classification, and a full /link/start download through a live 302 redirect); extension rebuilds cleanly; 11 node checks pass. Live end-to-end against the user's exact lnkd.in link through the running engine: formats returned (74/166/210 kbps mp4s), /link/start downloaded a real 91-second 640x360 h264+AAC mp4 (2.0 MB, ffprobe-verified). LinkedIn guest access is inherently rate-limited by LinkedIn itself, and a post that needs login still cannot be fetched without his cookies, which we never use without his explicit approval.

# Download any link 1.9.0, 1 December 2026

- The popup now has a "Download from a link" card (always visible, on any page, not only YouTube). Paste any http(s) link and press Fetch (or Enter): the engine asks yt-dlp for the link's formats and the normal Download panel opens in "Download from link" mode with the usual Basic Video/Audio quality lists and per-format download buttons. If yt-dlp supports the site, the download runs; if it does not, the panel shows the extractor's error. The Advanced per-codec tab and the playlist button are hidden in link mode (not supported there), and closing the panel returns it to the normal YouTube mode.
- Engine: two new endpoints, /link/formats (title, extractor name, duration, thumbnail and the same deduplicated format lists as /formats) and /link/start (starts the download with the same progress/pause/resume/cancel/rename-old machinery as YouTube downloads). Pasted URLs are validated (http/https only, no credentials, no whitespace, length cap) before reaching yt-dlp.
- The download core (run_single_download, resume) now carries an optional source_url: generic links target the pasted URL directly and fall back to yt-dlp's "best" format when a requested format fails, instead of the YouTube-only itag-18 fallback (which does not exist on other sites). YouTube behaviour is unchanged.
- Known limits: playlist links pasted into the card are rejected with a clear message (playlist downloads still work through the YouTube playlist flow). Audio from generic sites keeps the site's original container (no m4a re-extraction fallback). The link card lives in the popup only, not the floating player.
- Verification: 247 pytest tests pass (8 new link tests: URL validation, auth required, formats for a supported link, 400 for an unsupported site, playlist rejection, a real end-to-end download of a served media file through /link/start, the "best"-not-"18" fallback chain, and resume targeting the pasted URL); the live engine's /link/formats and /ping answered correctly by curl with a stub extractor; 11 node checks pass (10 filename + transport routing), including a new DOWNLOAD_LINK test that loads the real background.js under stubs and asserts the popup's message reaches /link/start with url, format_id and filename intact. Popup UI not browser-verified this time: the sandbox's branded Chrome 157 refuses --load-extension entirely ("--load-extension is not allowed in Google Chrome"), so the link card was verified by source review, syntax checks and the routing test only, not by clicking it in a real browser. Not tested: real Windows machine, Brave, real third-party sites against the packaged engine (yt-dlp supports 1000+ sites, but each site was not tried; the card honestly surfaces yt-dlp's own error when a site fails).

# Windows launcher non-ASCII path fix 1.8.1, 30 November 2026

- Fixed a crash where the engine launcher (windows_supervisor.py) died instantly on Windows with the message "Launcher failed. See supervisor.log for details." whenever its data-folder path contains non-ASCII characters (for example an Arabic Windows username inside %LOCALAPPDATA%). The supervisor printed that path to the console, and Windows consoles/pipes often use a legacy code page (cp1252) that cannot encode Arabic; the print raised UnicodeEncodeError and the whole launcher exited. stdout/stderr are now reconfigured with errors=replace at startup, so a non-ASCII path can never crash the launcher (the path is still written correctly to the UTF-8 log files).
- A launcher failure now also prints the real error traceback to the console, instead of only pointing at supervisor.log.
- Found by the private repo's "Windows runtime regression" check (3 failing launcher tests on a real windows-latest runner); the fix is commit fc3b104 there and both checks (CI + Windows runtime regression) are green with it.
- Verification: reproduced the exact runner crash locally with a forced cp1252 pipe (identical "Starting SaveZone ... Launcher failed" output and UnicodeEncodeError traceback in supervisor.log); after the fix the launcher starts and all 239 pytest tests pass, including the 45 Windows-runtime and playlist tests re-run under a forced cp1252 pipe; 10 node filename checks pass; extension rebuilds cleanly. Not tested: real Windows machine, Brave, real YouTube.


# Audio language (dubbing) 1.8.0, 30 November 2026

- New Audio Language selector for videos that have dubbed audio tracks (YouTube multi-language audio). Available in two places: the popup Settings panel ("Audio Language" row) and the floating mini player (a language dropdown next to CC and Sleep). The selector lists the current video's tracks (Original first, other languages by their English name). Switching reloads the audio in the chosen language and keeps the playback position; the choice is saved and applies to future videos that offer the same language. When a video has no dubs, both selectors show a disabled "Original only" with a tooltip saying the video has no dubbed audio tracks.
- The Default Quality dropdown now shows only the formats of the active language, so a quality choice can no longer silently switch the language. Changing the language clears any saved quality pick (each language has its own tracks).
- The popup selector stays in sync when the language is changed from the floating player or another tab (storage change listener).
- Engine: /stream accepts an audio_lang parameter and returns the video's audio_languages; language-aware format selection picks the best playable track of the requested language and falls back to the original for unknown languages.
- Fixes found during end-to-end testing: a language or quality change could be silently dropped if the previous load had failed (stale loading marker) - the reload is now forced with an explicit video id; the floating player's copy button could hang with no feedback when clipboard.writeText never settles on an unfocused page - it now falls back to the textarea method after 1.5s.
- Verification: 239 pytest tests pass (5 new language tests); full end-to-end pass in real Chrome (Linux, Xvfb) with a fake YouTube watch page and a stubbed engine: default load, floating player copy (Copied! pill) and refresh (Refreshed pill), language switch to Arabic from the floating player (Audio: Arabic pill, Arabic track loaded), popup selector synced to Arabic with quality filtered to the Arabic track, switch back to Original from the popup (original track restored), and a no-dub video showing disabled "Original only" in both selectors. Not tested: Windows, Brave, real YouTube.

# Floating player buttons 1.7.0, 30 November 2026

- The in-page floating mini player (the draggable panel over the YouTube page) now has the same two header buttons as the popup: copy video link + title, and refresh. Copy uses the page's current video and shows a small Copied!/No video pill inside the player; refresh re-syncs the player with the page (loads the current video if the player was stale, redraws state otherwise) with a spinning icon and a Refreshed pill. Neither button starts a drag of the player.
- Verification: content.js syntax checked with Node; 234 pytest tests pass; in real Chrome (Linux, Xvfb) with a fake YouTube watch page the floating player showed both buttons, copy produced the Copied! pill (clipboard write attempted with textarea fallback), and refresh produced the Refreshed pill without breaking the session. Not tested: Windows, Brave, real YouTube.

# Copy link + refresh 1.6.0, 30 November 2026

- New copy button in the popup header (link icon): copies the current YouTube video's title and canonical link together (title on the first line, URL on the second) for sharing. Title comes from the loaded session, the track row, or the tab title, whichever is available first. Uses the clipboard API with a textarea fallback. Shows an error toast when the active tab is not a YouTube video.
- New refresh button in the popup header: re-queries the active tab and engine session and redraws the popup, with a spinning icon and a short confirmation toast. Useful after navigating to another video without reopening the popup.
- Verification: popup.js syntax checked with Node; 234 pytest tests pass; in real Chrome (Linux, Xvfb) with a fake YouTube watch page the copy button wrote "title + canonical URL" to the clipboard and toasted, on a non-YouTube tab it showed the error toast, and refresh re-fetched state without errors. Not tested: Windows, Brave, real YouTube.

# Time Range picker 1.5.0, 28 November 2026

- Replaced the per-card period pills with one Time Range dropdown for the whole Listening History panel (user request with reference design): presets Today, Yesterday, Last 24 Hours, Last 7 Days, Last 14 Days, Last 30 Days, This Month, Last Month, All time, plus custom Start/End date pickers with an Apply button. The choice applies to both stat cards and is saved across popup opens (rangePreset / rangeStart / rangeEnd).
- The "Daily listening - last 7 days" chart is unchanged and still fixed to 7 days.
- Note: usage history is recorded per calendar day, so "Last 24 Hours" covers today and yesterday (day granularity).
- Verification: popup.js syntax checked with Node; 234 pytest tests pass; in real Chrome (Linux, Xvfb) the unpacked 1.5.0 popup with seeded history showed correct sums for each preset and a custom range, and the choice persisted across reopen. Not tested: Windows, Brave, real YouTube.

# Stats filtering 1.4.0, 28 November 2026

- The Bandwidth saved card now has its own Today / 7d / 30d / All period pills, independent of the Time listened card. Each card filters its own numbers, and each card's label names the active period.
- Both period choices are saved and restored when the popup reopens.
- New "Daily listening · last 7 days" bar chart under the stat cards, built from the existing usage history. Each bar is one day; hovering a bar shows that day's listening time and approximate savings. Hidden when there is no history.
- Stats values now refresh even when no video is loaded or the extension toggle is off.
- Verification: popup.js syntax checked with Node; 234 pytest tests pass; in real Chrome (Linux, Xvfb) the unpacked 1.4.0 popup with seeded history showed independent period filtering on both cards, persisted choices across reopen, and the daily chart. Not tested: Windows, Brave, real YouTube.

# Fresh-install package (24 Nov 2026)
Added FIRST_RUN_Brave.cmd (Python check, opens Brave extensions page and the extension folder, then runs setup+start). Update guides removed. Launcher not executed on Windows.

# Brave audio path 1.1.0, 24 November 2026

- Audio now plays from an extension-origin offscreen document (`offscreen.html`, `offscreen.js`, permission `offscreen`) instead of an `<audio>` element inside the YouTube page. The page-level element loaded `http://127.0.0.1` media from an https page, which Brave's local-network permission, Shields and mixed-content rules can block.
- `remote_audio.js` gives `content.js` an audio-like object (src, play, pause, seek, volume, muted, rate, events) backed by the offscreen element. `background.js` routes commands and events per tab and cleans up when a tab closes.
- If the offscreen path fails before audio loads (or the browser has no offscreen API), the extension retries once with the old page-level element.
- Chrome closes an offscreen audio page after about 30 s without audio. The proxy restores source, position, volume and speed on the next play.
- Real-path check (below) plus validation: existing 210 pytest tests pass; syntax checks for all JS; in real Chrome 157 (Linux, Xvfb) the unpacked extension played a test tone through the offscreen page, honored volume/rate, seek (with a Range-capable server) and pause, and reported a connection failure as media error code 4. Second check: real content.js on a fake https www.youtube.com page (host-mapped to localhost) with the real engine (yt-dlp stubbed to a local tone file): status reached playing, the engine served /audio, audio came from the offscreen page and no page <audio> element existed. With the offscreen permission removed, the first load failed with media error 4 and the page-level retry played (one retry /stream call, no error card, no duplicate retry). Not tested: real YouTube, Windows, Brave itself.

---

# Windows repair 1.0.2, 22 November 2026

This is a repair of the supplied 1.0.1 project. It is not a confirmed diagnosis of the user's computer. Windows and Brave were not available for native execution.

## Confirmed defects and changes

- The connect probe previously treated every result except three refusal codes as proof of an occupied port. It now reports listening, refused, or unknown, with the raw error code. Only a successful connection blocks startup. On an inconclusive probe, uvicorn's own bind decides whether it can start. An unrelated listener is never killed.
- Blocking yt-dlp extraction in `/stream`, `/formats` and `/playlist/info` ran on the API event loop. These handlers now run in FastAPI's worker pool, so a slow stream lookup does not freeze `/ping`. This removes a cause of false supervisor health failures.
- The audio proxy discarded the extractor's HTTP headers and replaced its User-Agent. The selected headers are now preserved in the engine cache and used for the upstream request, together with the client's Range. Local auth, Host, Origin and conflicting Range headers are not forwarded. Extractor headers are not sent to the quality-menu JSON response.
- URL-less and manifest-only formats are no longer selected as directly proxyable media. The non-WebM quality list no longer duplicates every entry.
- The content-script relay now treats a status-zero response as a connection failure instead of a generic extraction failure. Server error details and browser media error codes are visible. Diagnostic strings are assigned using `textContent`, never interpolated as HTML.
- Extraction and upstream failures are recorded in the engine log. `doctor` retains HTTP/TCP failure details instead of returning empty objects. `SAVEZONE_REPORT.cmd` produces a separate, reviewable text report with listener identity and recent logs. It does not stop processes or change settings.
- The extension version is 1.0.2. The in-place Arabic upgrade guide preserves the existing extension path and avoids removing the extension or deleting user data. Dependencies are unchanged.

## Validation performed for 1.0.2

- Before repair, six new regression cases failed: three ambiguous socket-error codes, health blocked by slow extraction, lost cached extractor headers, and replaced upstream User-Agent.
- After repair, 210 pytest tests passed on Linux with Python 3.10.12 and 3.12.16. This includes 12 new incident-regression cases. A real uvicorn child starts and stops when the pre-check is inconclusive. Existing occupied-port, duplicate-start, crash-restart and stop-safety tests still pass.
- The slow-extraction regression holds extraction for 1.5 seconds while requiring `/ping` to return within 0.75 seconds.
- Three JavaScript transport cases passed: offline, blocked network, and a real HTTP error response. The existing 10 filename assertions and syntax checks for shipped JavaScript passed.
- Actual unpacked extension service worker and popup loaded in Chromium 159 on Linux without popup page errors. The actual revised error-card function was rendered in a local fixture and inspected. A diagnostic string containing HTML stayed text. This is not a live YouTube playback test.
- The updated Arabic guide was rendered and inspected at desktop and mobile widths. No horizontal overflow was detected.
- All three PowerShell files parsed with PowerShell 7.7 on Linux. This is syntax validation, not Windows PowerShell 5.1 execution.

## Still required

The actual Windows report, engine READY result, and audio retry are still needed to settle this incident. No live YouTube playback or download is claimed. Native Windows startup, file locking and stop signals, and Brave local-network behavior remain unverified here. Do not disable protection globally or stop arbitrary processes to hide the failure.

Brave's local-network permission differs by version. Newer builds separate it from Shields. If the engine is healthy but browser audio fails, inspect YouTube's site-specific permission. Granting that permission allows the website to reach local services, not only SaveZone. Do not prescribe old flags or an old settings URL without checking the browser version.

References for the diagnostic distinctions:
- Microsoft Winsock error meanings: https://learn.microsoft.com/en-us/windows/win32/winsock/windows-sockets-error-codes-2
- Brave local-network permission change: https://github.com/brave/brave-browser/issues/51843
- Earlier Brave permission explanation, historical: https://brave.com/privacy-updates/27-localhost-permission/

The following section records the previous 1.0.1 preparation, not additional 1.0.2 testing.

---

# SaveZone Windows preparation, 1.0.1

Prepared from the supplied SaveZone source archive on 2026-11-22. Original author credits and license are retained. This is an editable project, not a signed installer or a standalone EXE.

## Start on Windows

Target: Windows 10/11 x64, Chrome or Edge, 64-bit Python 3.10 or newer. Python 3.12 is recommended. Internet is needed for first setup and for YouTube playback/downloads.

1. Extract the entire archive to a normal writable, permanent folder.
2. Run `SETUP_Windows.cmd`. Wait for `SETUP COMPLETE`.
3. In `chrome://extensions` or `edge://extensions`, enable Developer mode, choose Load unpacked and select the **extension** subfolder. Disable an older loaded copy first.
4. Run `START_SaveZone.cmd`. Wait for `READY`. Keep the window open, then refresh the YouTube page.
5. Use `STOP_SaveZone.cmd` to stop. Finish downloads first.

The illustrated Arabic guide is `START_HERE_AR.html`; a plain-text guide is `README_WINDOWS_AR.txt`.

Optional: `ENABLE_StartAtLogin.cmd` creates a current-user Startup shortcut for the next sign-in. It starts minimized, not as a Windows system service. `DISABLE_StartAtLogin.cmd` removes it. No startup item is installed merely by extracting the archive or running setup.

## Changes

- Replaced the Windows batch/PowerShell startup chain. The original wrapper disabled its own monitoring loop during entry, tracked a command-shell PID instead of the engine process, and used a detached PowerShell job that could not reliably outlive its parent.
- Added a standard-library Python supervisor with an OS-backed single-instance lock, actual child-process ownership, engine/instance-aware health checks, bounded restarts, a stop request tied to the running instance, and readable logs.
- A busy port is reported, never used as permission to kill an unrelated process. Stale PID files do not cause a process kill.
- Fixed restart checks so a recently closed listening socket does not look like a conflicting server merely because of TCP TIME_WAIT.
- Removed the need to install or bootstrap `uv` for Windows use. The setup uses Python's built-in `venv` and pip with a hash-locked requirements export.
- Kept the Python environment and logs in `%LOCALAPPDATA%\SaveZone`, away from the extension files. Setup verifies imports, middleware creation and the packaged FFmpeg executable. Normal start reuses a valid runtime, without installing dependencies each time.
- Added a clean `extension` subfolder and a repeatable `build_extension.py` script. Only browser assets go there. Edit the root sources, then run this script before reloading the extension.
- Switched Windows settings to `%APPDATA%\SaveZone`, with a fallback reader for the old `.config\savezone` settings. Empty/invalid settings no longer silently select the project directory.
- Resolve Windows' configured Downloads folder, including redirected Downloads, with the user-home Downloads folder as fallback.
- Added Windows-safe download title handling while retaining Arabic/Unicode text; handle reserved device names, illegal characters, trailing dots/spaces and long titles. Avoid splitting emoji surrogate pairs.
- Added Windows filename handling and a filename-length limit to the downloader. Enabled normal TLS certificate verification instead of disabling it, and bounded extractor socket timeouts/retries.
- Raised the declared Python minimum to 3.10, consistent with the existing union-type syntax. The Docker base now uses Python 3.12 for that consistency. Docker was not built as part of this task.
- Corrected the extension's in-popup setup instructions. Extension version is now 1.0.1.
- Added `tests/test_windows_runtime.py`, `tests/test_download_names.js` and a Windows CI workflow. The workflow is supplied for a future repository run; it was not published or executed remotely.

## Validation actually performed

- Original baseline: 173 pytest tests passed before changes.
- Final suite: 198 pytest tests passed on Linux with Python 3.10.12 and again with Python 3.12.16. This includes 25 new runtime/API tests, alongside the original suite.
- Real subprocess tests start the shipped supervisor and an actual uvicorn child, check health, reject a duplicate start, recover after an engine child crash, stop cleanly, leave occupied-port listeners alone and ignore stale stop/PID state. Runtime test paths include spaces and Arabic characters.
- API tests cover authentication, save-folder persistence, empty/invalid config, path traversal rejection and allowed/disallowed CORS preflights. These are local tests, not a full security audit.
- 10 JavaScript filename assertions passed; all shipped JavaScript files parsed with `node --check`.
- PowerShell files parsed with the PowerShell 7.7 parser on Linux. The scripts are written for Windows PowerShell 5.1, but this is not native Windows execution.
- A fresh Python 3.12 environment installed the exported requirements with pip hash verification and passed the engine/FFmpeg self-check. The Windows x64 Python 3.12 dependency resolution and its wheels, including FFmpeg and Windows-specific dependencies, were fetched with hash checks. They were not installed or executed on Windows here.
- Loaded the actual unpacked extension into Chromium 159 on Linux using a temporary, unsigned-in browser profile. Its service worker loaded, the popup had no JavaScript page errors, and online/offline engine status switched correctly. Inspected screenshots of the popup, its revised setup guide and the Arabic guide at desktop and mobile widths.

## What remains unverified or limited

- No Windows device was available. Native cmd.exe/PowerShell 5.1 execution, Windows registry Downloads lookup, Windows file locking/process signals and Startup shortcut behavior still need a Windows smoke test.
- No live YouTube playback, full download, merge, playlist run or authenticated video flow was verified. YouTube access and format availability can change by region/account and over time. Local engine readiness does not prove every video or quality will work.
- The original engine's download queue/history are in-memory. An engine stop, crash or supervisor restart can interrupt downloads and clears that state; automatic restart is not durable download recovery.
- Python is not bundled. First setup is online, and this is not an offline-install package. Do not copy a Linux or another machine's virtual environment into it.
- The existing local API token is not an account-grade authentication system. The launcher binds to `127.0.0.1` only. Do not expose the API to a network or the internet.
- Runtime storage is shared by this user's copies of SaveZone. Stop the old copy before starting another, and do not move a folder while a Startup shortcut points to it.

## Developer commands

```text
uv sync --locked --python 3.12
uv run --locked pytest
node tests/test_download_names.js
uv run --locked python -B build_extension.py
```

After changing dependencies, update `uv.lock` and re-export the Windows requirements:

```text
uv lock
uv export --no-dev --no-emit-project --format requirements-txt --output-file requirements-windows.txt
```

Re-run setup after a dependency change. Do not overwrite an existing user's runtime or Downloads folder with test files. Logs may contain private paths or media titles, so review them before sharing.

## 1.2.0
- Folder picker: "Browse..." button in Save Location opens a Windows folder dialog (mouse). Typed path stays as a fallback.
- Subtitles: optional .srt files saved next to downloads (Settings > Save subtitles, languages default ar,en) and captions shown in the mini-player (CC button).
- Sleep timer in the mini-player: 15-120 min or end of video, fades out then pauses.
- If a caption cannot be fetched, the download retries without subtitles so the media still saves.
- Not verified on real Windows/Brave: the PowerShell folder dialog and real YouTube captions.

## 1.3.0
- Engine runs in the background with no window: hidden_launcher.vbs starts pythonw.exe (START_SaveZone.cmd, FIRST_RUN_Brave.cmd, optional sign-in shortcut).
- The extension starts the engine itself when it is offline, through a native messaging host (native_host.py/.bat, registered per-user in HKCU for Brave, Chrome and Edge by FIRST_RUN_Brave.cmd (RegisterHost) and START_SaveZone.cmd). The extension ID is fixed by the manifest key.
- STOP_SaveZone.cmd stops the engine until the extension needs it again. DISABLE_StartAtLogin.cmd removes sign-in start and the host registration.
- Credit: popup footer shows "Enhanced by Islam Tareq" with the upstream author kept as "Based on SaveZone by Abdelrahman Zaki (MIT)". LICENSE is unchanged; NOTICE.txt added.
- Not verified on real Windows/Brave: pythonw hidden start, the registry registration, Brave honoring the native host, and a possible brief console flash from native_host.bat.
- Sign-in start is optional only (ENABLE_StartAtLogin.cmd). DISABLE_AutoStart_Completely.cmd stops the engine and removes both sign-in start and the browser host.
- The extension ID is now fixed by a manifest key (it differs from an older unpacked install): remove the old copy in brave://extensions and Load unpacked the new extension folder.
- 1.3.0 fix: registering the browser host failed on real Windows (PowerShell joined the three registry paths into one). Fixed, with a regression test.
