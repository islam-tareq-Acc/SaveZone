# SaveZone Privacy Policy

Last updated: 15 December 2026

SaveZone is a browser extension plus a local engine that runs on your own computer. This policy describes exactly what the extension and the engine do with information. It is written to be checked against the code: every claim below is something you can verify in this repository.

## Summary

- No account is required, and none exists.
- No analytics, telemetry, advertising or crash reporting is built in.
- Nothing is sent to the developer. There is no project server to send it to.
- All settings, logs and downloaded files stay on your computer.

## What SaveZone stores on your machine

**In the browser (extension local storage):** your preferences, such as the default audio mode, the interface language (Arabic or English), the theme, the preferred audio format and quality, playback speed, overlay style, volume, subtitle languages, and a local counter of listening time and bandwidth saved. This storage is part of the browser profile and is not transmitted anywhere.

**In the engine folders:** a small settings file (for example the download folder you picked) and log files written so you can diagnose a failure. The folders are:

- Windows: `%LOCALAPPDATA%\SaveZone` for logs and `%APPDATA%\SaveZone` for settings
- Linux: `~/.local/state/savezone` for logs and `~/.config/savezone` for settings

Which log files you will find depends on how the engine was started: the Windows supervisor writes `engine.log` and `supervisor.log` into the Windows log folder above, and on Linux `run_engine.sh` writes `engine.log` and `restart.log` into the project folder.

**Downloaded files:** audio, video and subtitle files are written to the folder you choose, which defaults to your Downloads folder. They are never uploaded anywhere by SaveZone.

**The session cookie file:** if you press "Use my browser session", the extension reads this browser's cookies for the site you are downloading from (YouTube by default) and hands them to the engine, which writes them to `session_cookies.txt`:

- Windows: `%LOCALAPPDATA%\SaveZone\session_cookies.txt`
- Linux: `~/.local/state/savezone/session_cookies.txt`

That file is **plaintext**, readable by anything running as your user, and it is created with permissions `0600` (owner read and write only) on Linux and macOS. It is kept until you press Stop in Settings, until you clear it, or until you delete the file; it is not deleted when the engine stops. Its contents are the cookies themselves, which means a copy of that file is as good as being signed in to that site until the cookies expire.

The file is read by yt-dlp, which sends those cookies to the site they belong to: to YouTube when it resolves a video, and to any other site that has entries in that file when you download from it. That is the whole purpose of the feature (a signed-in session is what makes downloads work), and it is also the reason the file is sensitive. Nothing else reads it, and SaveZone never sends it anywhere else.

**When you decline a site's permission:** if you paste a link to a site other than YouTube and decline the permission Chrome asks for, that link is resolved and downloaded with no cookie file at all. The saved session is not used for it, even if the file already has cookies for that site from an earlier download, and the cookies the download itself receives are not written back into the file. The popup says which site the saved session belongs to, so a session saved for one site is never shown as a sign-in somewhere else.

## What leaves your computer

Only these requests:

1. **YouTube requests.** To resolve a playback stream and to read a video's formats, the engine asks YouTube and its media hosts for the data the page would normally load itself. These requests carry no identifier from SaveZone beyond what a normal browser request to YouTube contains.
2. **Links you paste in.** If you use the "download from a link" field, the engine fetches that URL through yt-dlp, exactly as a command-line download would.
3. **Thumbnails.** The popup and the floating player load video thumbnails from YouTube's image host so the interface can show them.

4. **Keeping the downloader current.** The engine asks PyPI for the latest `yt-dlp` version at startup and again every 24 hours, and when a newer release exists it installs it with `pip` so downloads keep working as YouTube changes. Both are plain HTTPS requests to `pypi.org` and its file host: a version query, then the wheel for the `yt-dlp` package itself. No identifier from SaveZone is attached, nothing about you or your downloads is sent, and the update is the same package you would install yourself. To turn it off, set the environment variable `SAVEZONE_NO_UPDATE_CHECK=1` before starting the engine; it then never contacts PyPI and only reports when the installed downloader is getting old.

Rolling a bad release back is done entirely on your machine from a copy SaveZone keeps in its settings folder. It needs no network.

The downloads and the single check described below are the only other outbound traffic. Each download can be refused.

- **yt-dlp itself** comes from PyPI, and only when the background check finds a newer release. It is installed at the next start by the launcher's pre-flight step, never under a running engine. Refuse it with `SAVEZONE_NO_UPDATE_CHECK=1`.
- **yt-dlp-ejs**, YouTube's challenge scripts: a small pure-Python package installed from PyPI, because YouTube signs its stream URLs with a JavaScript challenge and playback fails without the scripts. Refuse it with `SAVEZONE_NO_CHALLENGE_SCRIPTS=1`, or `"challenge_scripts_download": false` in `settings.json`. When the download is allowed but the package is not installed locally (a uv venv without pip, or a failed install), yt-dlp fetches the same scripts from GitHub once, and the refusal switch turns that path off too.
- **Deno 2.9.9**, the JavaScript runtime that runs that challenge: one archive of about 45 MB from `https://github.com/denoland/deno/releases/download/v2.9.9/`, unpacked into the engine's state folder. Its sha256 is pinned and an archive that does not match is refused. Refuse the download entirely with `SAVEZONE_NO_JS_RUNTIME_DOWNLOAD=1`, or `"js_runtime_download": false` in `settings.json`; the engine then runs on whatever JavaScript runtime it can find, and YouTube playback may fail without one.
- **The extension update check**: one GET to `https://api.github.com/repos/AbdelrhmanUZaki/SaveZone/releases/latest`, at most once a day, to learn the newest SaveZone release. The request carries no identifier and asks for public release metadata only; the answer is stored in the extension's local storage and shown in the popup.

None of these requests carries anything about you: they are plain downloads from PyPI and GitHub, with no identifier, no query about your media and no telemetry. Beyond them, the extension's own scripts talk only to the local engine at `127.0.0.1:18743`; there is no call to any developer-owned or third-party service, no analytics and no crash reporting, and no usage data is collected, sold or shared.

## Permissions and why each one exists

| Permission | Why SaveZone needs it |
| --- | --- |
| `activeTab`, `scripting` | Control the YouTube page you have open, only after you press the extension button |
| `tabs` | Identify which tab is playing audio so pause, resume and per-tab mode work correctly |
| `cookies` | Read this browser's cookies for the site you are downloading from, and only when you press "Use my browser session" or paste a link on that site. Nothing is read in the background, and nothing is read for a site you have not asked to download from |
| `storage` | Keep your settings and the local listening counter in the browser |
| `offscreen` | Continue audio playback after you navigate away from the video page |
| `nativeMessaging` | Start the local engine on your computer when the popup needs it |
| Host access to `youtube.com`, `googlevideo.com` | Read video metadata and media streams for playback and download |
| Host access to `127.0.0.1:18743`, `localhost:18743` | Talk to the local engine, which listens only on the loopback interface |
| Optional host access, asked per site | When you paste a link to a site other than YouTube, the extension asks Chrome for permission to read cookies on that one site, at that moment. Declining costs you nothing except cookies on that site: the link still resolves and downloads, with no cookie file used or written for that run. SaveZone never asks for `all_urls`, and a permission you grant covers that one host until you remove it in Chrome's extension settings |
| Auto-detect on an enabled site (optional, off by default) | On a site you tick in the popup and grant permission to, `detect.js` reads the page URL and its media URLs (`<video>`, `<audio>`, Open Graph and Twitter metadata, media links) to show one download button. It runs only on those origins and never on YouTube. The list of enabled origins stays in the extension's local storage; unticking the site removes the detector and the permission |

The engine binds to `127.0.0.1` only. It is not reachable from your network or the internet, and it requires the request header the extension sends. Web pages cannot call it: the engine only answers requests whose origin is the extension itself or youtube.com.

## Retention and deletion

Data stays until you delete it:

- Clear the local listening history from the popup's Stats panel, or by removing the extension (which deletes its browser storage).
- Delete the engine folder to remove settings and logs.
- Delete downloaded files wherever you saved them.

Full uninstall steps are in the README ("Uninstall and cleanup").

## Children

SaveZone is a general-purpose media tool and is not directed at children. It does not collect personal information from anyone.

## Limited Use disclosure

SaveZone's use of information received from the browser extension APIs adheres to the Chrome Web Store User Data Policy, including the Limited Use requirements. SaveZone does not use or transfer user data for advertising, does not sell user data, and does not use or transfer user data for purposes unrelated to its single purpose: playing YouTube audio through a local engine and downloading media at the user's request.

## Changes to this policy

If a future version changes what is stored or transmitted, this file will be updated in the same release and the date at the top will change. The repository history shows every revision.

## Contact

Questions or reports: open an issue at https://github.com/AbdelrhmanUZaki/SaveZone/issues. For anything security related, report it privately rather than in a public issue.
