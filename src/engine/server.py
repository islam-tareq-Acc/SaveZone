import base64
import ipaddress
import json
from datetime import date
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import uuid
from urllib.parse import urlencode, urlsplit
from contextlib import asynccontextmanager
from pathlib import Path

import engine_restart
import engine_updates
import imageio_ffmpeg
import js_runtime
import uvicorn

try:
    import yt_dlp
except Exception as _ytdlp_import_error:  # noqa: BLE001
    # A bad auto-update must not brick the engine: put the last working copy
    # back and try once more before giving up on starting at all.
    engine_updates.log_event("import", f"yt_dlp failed to import: {_ytdlp_import_error}")
    if not engine_updates.restore_backup():
        raise
    import yt_dlp  # noqa: F811
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from platform_paths import downloads_dir, settings_dir, state_dir


class SavePathRequest(BaseModel):
    path: str


class SubtitleSettingsRequest(BaseModel):
    enabled: bool | None = None
    langs: str | None = None


class FormatSpec(BaseModel):
    """What the picked quality means, not which format one video has.

    The popup picks a quality from the playlist's FIRST video. That video's
    format id does not exist on every other entry, which is how a batch used
    to fail with "This video does not offer that format". These numbers let
    the engine express the same choice as a selector every entry satisfies.
    """
    height: int | None = None
    fps: float | None = None
    abr: int | None = None
    ext: str | None = None
    has_audio: bool | None = None


class PlaylistStartRequest(BaseModel):
    playlist_id: str
    kind: str = "audio"  # "audio" | "video"
    format_id: str | None = None
    format_spec: FormatSpec | None = None
    start: int | None = None  # 1-based inclusive
    end: int | None = None


class LinkPlaylistStartRequest(BaseModel):
    """A pasted playlist link, downloaded as a batch like a playlist page."""
    url: str
    kind: str = "video"
    format_id: str | None = None
    format_spec: FormatSpec | None = None
    start: int | None = None  # 1-based inclusive
    end: int | None = None
    cookies: int = 1


FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()
API_AUTH_TOKEN = "savezone-local-2026"

# One source for the engine version: /ping reports it and the tests compare it
# with manifest.json, so a release bump is this line plus the two manifests.
ENGINE_VERSION = "1.2.0"

# Every engine process gets an identity, whichever launcher started it. The
# popup needs it to tell "the engine restarted" from "the same process is
# still answering", and run_engine.sh never set one before, so /ping answered
# an empty string and two different processes looked identical.
ENGINE_INSTANCE_ID = os.getenv("SAVEZONE_INSTANCE_ID") or uuid.uuid4().hex
ENGINE_STARTED_AT = time.time()

# Resolved stream URLs are cached so /stream followed by /audio doesn't
# extract the same video twice. googlevideo URLs live ~6h; refresh hourly.
STREAM_URL_TTL_SECONDS = 3600
_stream_url_cache: dict[str, dict] = {}
_stream_url_cache_lock = threading.Lock()

# Both caches are bounded: nothing used to remove anything, so a long-running
# engine kept every URL and playlist it had ever resolved.
STREAM_CACHE_MAX_ENTRIES = 64
PLAYLIST_CACHE_MAX_ENTRIES = 8

# YouTube changes often enough that a yt-dlp older than this starts failing on
# whole classes of videos. /ping reports the age so the popup can say the
# engine needs an update instead of the failure looking like a SaveZone bug.
YTDLP_STALE_AFTER_DAYS = 45


def ytdlp_age_days(version: str | None = None) -> int | None:
    """Days since the installed yt-dlp was released, from its dated version.

    yt-dlp versions look like 2026.12.6 or 2026.10.21.3. Anything else (a dev
    build, a fork) returns None, and then no age is claimed for it.
    """
    raw = version if version is not None else getattr(yt_dlp.version, "__version__", "")
    match = re.match(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})", str(raw or ""))
    if not match:
        return None
    try:
        released = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None
    return max(0, (date.today() - released).days)


def _prune_expired(cache: dict, now: float, ttl_seconds: float, stamp_key: str, max_entries: int) -> None:
    """Drop expired entries and keep a cache bounded.

    Call under the cache's lock, before inserting.
    """
    for key in [k for k, v in cache.items() if now - (v or {}).get(stamp_key, 0) >= ttl_seconds]:
        cache.pop(key, None)
    while len(cache) > max_entries:
        oldest = min(cache, key=lambda k: cache[k].get(stamp_key, 0))
        cache.pop(oldest, None)

# Persist the chosen save folder so it survives engine restarts.
SETTINGS_DIR = settings_dir()
STATE_DIR = state_dir()
SETTINGS_FILE = SETTINGS_DIR / "settings.json"


def load_persisted_save_path() -> Path | None:
    try:
        source = SETTINGS_FILE
        legacy = Path.home() / ".config" / "savezone" / "settings.json"
        if not source.exists() and os.name == "nt" and legacy.exists():
            source = legacy
        data = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        raw_path = data.get("save_path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            return None
        path = Path(os.path.expanduser(raw_path)).resolve()
        if path.is_dir():
            return path
    except (OSError, ValueError):
        pass
    return None


def read_settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_settings(update: dict) -> None:
    """Merge keys into settings.json so one setting never erases another."""
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        data = read_settings()
        data.update(update)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, SETTINGS_FILE)
    except OSError:
        traceback.print_exc()


def persist_save_path(path: Path) -> None:
    write_settings({"save_path": str(path)})


DEFAULT_SUBTITLE_LANGS = "ar,en"
_LANG_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


def parse_langs(raw: str | None) -> list[str]:
    out: list[str] = []
    for part in re.split(r"[,\s;]+", raw or ""):
        if part and _LANG_RE.match(part) and part not in out:
            out.append(part)
    return out[:6]


def get_subtitle_settings() -> dict:
    data = read_settings()
    langs = parse_langs(data.get("subtitle_langs")) or parse_langs(DEFAULT_SUBTITLE_LANGS)
    return {"enabled": bool(data.get("subtitles_enabled", False)), "langs": ",".join(langs)}


SAVE_PATH = downloads_dir()
_persisted_path = load_persisted_save_path()
if _persisted_path is not None:
    SAVE_PATH = _persisted_path

@asynccontextmanager
async def lifespan(app: FastAPI):
    # A cookie file written by an older build lives in the settings folder;
    # move it once so an existing session is not lost.
    migrate_session_cookies()
    # A restart on the version that was just installed finishes the update; the
    # popup stops saying "restart to finish the update" from here.
    engine_updates.clear_pending_restart_on_start()
    # The install does not happen here. The launchers run preflight_install.py
    # before they start this process, so the files are swapped while no process
    # that has imported yt_dlp exists. This process only reports the state, and
    # closes its yt-dlp routes while a pre-flight that is still running (a
    # second start) is swapping files underneath it.
    watch_preflight_install()
    # Background only: a slow or offline PyPI never delays the first request.
    # The check records a release and nothing else: the footer button is the
    # only thing that restarts the engine mid-session, and the next start
    # installs whatever was recorded.
    engine_updates.start_background_updater()
    # YouTube's signed stream URLs need a JavaScript runtime; a normal Windows
    # install has none, so fetch one once in the background. Nothing waits on
    # it: until it lands the engine answers exactly as it did before.
    # log_event takes (kind, message); js_runtime logs one line, so give it an
    # adapter instead of the function itself. Passing log_event directly raised
    # TypeError inside the thread and the download never started at all, which
    # is why a fresh Windows install still said "runtime: none found".
    js_runtime.ensure_runtime_in_background(
        log=lambda message: engine_updates.log_event("js-runtime", message)
    )
    # A plain `pip install yt-dlp` has no challenge scripts. The updater would
    # add them on its next install, but not until a newer release exists, so ask
    # for them once here instead of waiting.
    if js_runtime.ejs_version() is None and not running_under_pytest():
        threading.Thread(target=engine_updates.ensure_challenge_scripts, daemon=True,
                         name="savezone-ejs").start()
    yield
    shutdown_active_downloads()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^((chrome-extension|moz-extension)://.*|https://([a-z0-9-]+\.)?youtube\.com)$",
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["X-SaveZone-Auth", "Content-Type"],
    # The content script runs on https://youtube.com and calls this localhost
    # engine; Private Network Access preflights require this to pass.
    allow_private_network=True,
)

ACTIVE_DOWNLOADS: dict[str, dict] = {}
_downloads_lock = threading.Lock()
TERMINAL_DOWNLOAD_STATES = {"finished", "cancelled", "error", "already_exists"}

# Playlist batch downloads: orchestration lives in the engine (a resident
# daemon), not the extension (ephemeral popup / MV3 service worker).
PLAYLIST_BATCHES: dict[str, dict] = {}
_batches_lock = threading.Lock()
BATCH_TERMINAL_STATES = {"finished", "cancelled"}
MAX_PLAYLIST_SIZE = 100
MAX_FINISHED_BATCHES = 10
BATCH_INTER_ITEM_DELAY_S = 1.5
# yt-dlp's own guidance is a pause between YouTube downloads; a burst is what
# turns a batch into a bot check.
BATCH_INTER_ITEM_YOUTUBE_DELAY_S = 5.0

# A YouTube mix (playlist id starting with RD) is endless: "download all"
# would never finish, so a mix is capped unless the user asks for a range.
MIX_MAX_ITEMS = 25

# A 429 is transient. One pause and one retry turns "it failed" into
# "it waited" without hiding a real refusal.
RATE_LIMIT_RETRY_DELAY_S = 20.0

# YouTube clients that currently need no PO Token (yt-dlp PO Token Guide, July
# 2026), tried in order so one blocked client cannot stop a download. None means
# yt-dlp's own token-free default.
YOUTUBE_CLIENT_CHAIN: tuple[str | None, ...] = (
    None,            # yt-dlp's default selection (token-free clients)
    "android_vr",    # no PO Token; everything except "made for kids"
    "tv",            # no PO Token; DRM without cookies in some cases
    "web_safari",    # HLS formats, no GVS token needed
    "web_embedded",  # no PO Token; only embeddable videos
)
# There used to be a process-wide "preferred client" here that jumped to the
# front after any success. It leaked between videos and between tabs: one
# video's winner became the first attempt for every later video, including a
# video in another tab, so a client that happened to work once could make a
# different video fail. The chain above is fixed on purpose.


def require_auth(x_savezone_auth: str | None) -> None:
    if x_savezone_auth != API_AUTH_TOKEN:
        raise HTTPException(status_code=401, detail="Unauthorized")


def resolve_save_path(path_str: str) -> Path:
    clean_path = Path(os.path.expanduser(path_str.strip())).resolve()
    return clean_path


def set_save_path_internal(path: Path) -> None:
    global SAVE_PATH
    SAVE_PATH = path.resolve()
    persist_save_path(SAVE_PATH)


def ensure_basename_filename(filename: str) -> str:
    candidate = filename.strip()
    if not candidate:
        raise HTTPException(status_code=400, detail="Filename is required")

    if Path(candidate).name != candidate:
        raise HTTPException(
            status_code=400, detail="Filename must not contain directories"
        )

    if "/" in candidate or "\\" in candidate:
        raise HTTPException(
            status_code=400, detail="Filename must not contain path separators"
        )

    return candidate


def ensure_within_save_path(path_value: str | Path) -> Path:
    candidate = Path(path_value).expanduser().resolve()
    try:
        candidate.relative_to(SAVE_PATH)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail="Path escapes the save directory"
        ) from exc
    return candidate


def is_tracked_completed_path(path: Path) -> bool:
    with _downloads_lock:
        for download in ACTIVE_DOWNLOADS.values():
            if download.get("state") not in {"finished", "already_exists"}:
                continue
            tracked_path = download.get("path")
            if tracked_path and Path(tracked_path).resolve() == path:
                return True
    return False


def sanitize_video_id(video_id: str) -> str:
    if not re.match(r"^[a-zA-Z0-9_-]{11}$", video_id):
        raise HTTPException(status_code=400, detail="Invalid video ID format")
    return video_id


def sanitize_link_url(url: str) -> str:
    """Validate a user-pasted media URL for the any-link downloader.

    http/https only, no credentials/whitespace, sane length. yt-dlp itself
    decides whether the site is supported; this is just input hygiene.
    """
    url = (url or "").strip()
    if not url or len(url) > 2048:
        raise HTTPException(status_code=400, detail="Invalid URL")
    if any(ch.isspace() for ch in url):
        raise HTTPException(status_code=400, detail="Invalid URL")
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        raise HTTPException(status_code=400, detail="Only http(s) links are supported")
    netloc = urlsplit(url).netloc
    if not netloc or "@" in netloc:
        raise HTTPException(status_code=400, detail="URLs with credentials are not allowed")
    if is_private_host(host_of(url)):
        raise HTTPException(status_code=400, detail="Local network links are not allowed")
    return url


# ---- Adult-site block for the link downloader -------------------------------
# /link/formats and /link/start hand any URL to yt-dlp, which will happily read
# adult sites. The block lives here, in the engine, so the popup (or a message
# from a page) cannot skip it. Two layers: the URL itself, and what yt-dlp
# reports about the media (age limit or a known adult extractor).
ADULT_BLOCKED = "ADULT_BLOCKED"

ADULT_DOMAINS = frozenset("""
4tube.com alphaporno.com anysex.com ashemaletube.com beeg.com bongacams.com
brazzers.com cam4.com chaturbate.com drtuber.com e-hentai.org empflix.com
eporner.com erome.com fansly.com fakehub.com gotporn.com hanime.tv hclips.com
hdzog.com hdzog.tube hellporno.com hitomi.la hotmovs.com hotmovs.tube
hqporner.com inporn.com javhd.com jerkmate.com livejasmin.com lovehomeporn.com
manyvids.com missav.com motherless.com moviefap.com myfreecams.com netfapx.com
nhentai.net nubiles-porn.com nudevista.com nuvid.com onlyfans.com porn.com
pornbox.com pornerbros.com pornflip.com pornhub.com pornhub.net pornhub.org
pornhubpremium.com pornhubpremium.net pornhubpremium.org pornone.com
pornotube.com pornovoisines.com pornoxo.com porntop.com porntrex.com
porntube.com privatehomeclips.com realitykings.com redtube.com rule34.xxx
sexu.com slutload.com smutty.com spankbang.com stripchat.com sunporno.com
thisvid.com thumbzilla.com tnaflix.com tubegalore.com tubepornclassic.com
txxx.com txxx.tube upornia.com vjav.com xhamster.com xhamster.desi
xhamster.one xhday.com xhms.pro xhvid.com xnxx.com xozilla.com
xvideos.com xvideos.es xxxymovies.com youjizz.com youporn.com zenporn.com
""".split())

# Whole host labels only: "sex.com" is blocked, "sussex.ac.uk" is not.
ADULT_LABELS = frozenset({
    "sex", "porn", "porno", "xxx", "hentai", "nsfw", "adult", "camsex", "sexcam",
})

# Substrings that are adult brands on their own. Kept away from words that show
# up in innocent hosts ("sex" inside sussex/essex, "tube" inside youtube).
ADULT_HOST_TOKENS = (
    "porn", "xxx", "hentai", "xnxx", "xvideos", "xhamster", "spankbang",
    "onlyfans", "chaturbate", "stripchat", "bongacams", "cam4", "brazzers",
    "realitykings", "bangbros", "manyvids", "fansly", "erome", "motherless",
    "hclips", "hdzog", "upornia", "vjav", "porntrex", "drtuber", "gotporn",
    "sunporno", "beeg", "tnaflix", "empflix", "moviefap", "thumbzilla",
    "youjizz", "eporner", "redtube", "youporn", "nuvid", "nudevista",
    "xozilla", "netfapx", "ashemaletube", "jerkmate", "myfreecams",
    "livejasmin", "missav", "nhentai", "hanime", "rule34", "hqporner",
    "thisvid", "tubegalore", "smutty", "pornone",
)

# yt-dlp extractor keys (lowercased) that are adult sites.
ADULT_EXTRACTORS = frozenset({
    "4tube", "alphaporno", "beeg", "bongacams", "cam4", "chaturbate",
    "drtuber", "empflix", "eporner", "hellporno", "lovehomeporn", "manyvids",
    "motherless", "moviefap", "nubilesporn", "nuvid", "pornflip", "pornhub",
    "pornhubpagedvideolist", "pornhubplaylist", "pornhubuser",
    "pornhubuservideosupload", "porntop", "porntube", "pornbox", "pornerbros",
    "pornovoisines", "pornoxo", "pornotube", "redtube", "sexu", "slutload",
    "spankbang", "spankbangplaylist", "stripchat", "sunporno", "tnaflix",
    "tnaflixnetworkembed", "txxx", "xhamster", "xhamsterembed", "xhamsteruser",
    "xnxx", "xvideos", "xxxymovies", "youjizz", "youporn", "zenporn",
})


def _is_private_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def is_private_host(host: str) -> bool:
    """True for loopback, private, link-local and internal hosts."""
    name = (host or "").strip().strip("[]").lower().rstrip(".")
    if not name:
        return True
    if name == "localhost" or name.endswith((".localhost", ".local", ".internal")):
        return True
    if _is_private_ip(name):
        return True
    try:
        infos = socket.getaddrinfo(name, None)
    except OSError:
        return False  # let yt-dlp report the real problem
    return any(_is_private_ip(info[4][0]) for info in infos)


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").strip(".").lower()
    except ValueError:
        return ""


def is_adult_url(url: str) -> bool:
    """True when a link points at a known adult site or adult host name."""
    host = host_of(url)
    if not host:
        return False
    if host in ADULT_DOMAINS:
        return True
    for domain in ADULT_DOMAINS:
        if host.endswith("." + domain):
            return True
    for label in host.split("."):
        if label in ADULT_LABELS or label in ADULT_HOST_TOKENS:
            return True
    return False


def is_adult_info(info: object) -> bool:
    """True when yt-dlp reports adult media (age limit or adult extractor)."""
    if not isinstance(info, dict):
        return False
    try:
        if int(info.get("age_limit") or 0) >= 18:
            return True
    except (TypeError, ValueError):
        pass
    for field in ("extractor_key", "extractor"):
        name = str(info.get(field) or "").strip().lower()
        if name and name in ADULT_EXTRACTORS:
            return True
    entries = info.get("entries")
    if isinstance(entries, (list, tuple)):
        for entry in entries:
            if is_adult_info(entry):
                return True
    return False


def is_adult_result(info: object) -> bool:
    """Adult check on what yt-dlp returned, not only on the URL we were given.

    The page URL matters: when a short link's redirect cannot be resolved here
    (unreachable hop, JavaScript or meta refresh), yt-dlp follows it itself and
    reports the real page as webpage_url/original_url. Without this check such
    a link would reach the adult site through the generic extractor.
    """
    if is_adult_info(info):
        return True
    if not isinstance(info, dict):
        return False
    for field in ("webpage_url", "original_url"):
        value = info.get(field)
        if isinstance(value, str) and value and is_adult_url(value):
            return True
    entries = info.get("entries")
    if isinstance(entries, (list, tuple)):
        for entry in entries:
            if isinstance(entry, dict) and is_adult_result(entry):
                return True
    return False


# What the popup says for each class of yt-dlp failure. yt-dlp's own text is
# English jargon wrapped in "ERROR: [extractor] id:" and the user was reading it
# verbatim in the download list.
DOWNLOAD_ERROR_HINTS = (
    ("in your country", "This video is not available in your region."),
    ("not available from your location", "This video is not available in your region."),
    ("confirm your age", "This video is age-restricted and cannot be downloaded."),
    ("age-restricted", "This video is age-restricted and cannot be downloaded."),
    ("private video", "This video is private."),
    ("members-only", "This video is for channel members only."),
    ("this video is unavailable", "This video is unavailable."),
    ("video unavailable", "This video is unavailable."),
    ("requested format is not available", "This video does not offer that format. Pick another quality."),
    ("no video formats found", "This video has no downloadable formats."),
    ("no audio format found", "This video has no audio track to download."),
    ("no space left on device", "The save folder is full. Free some space and try again."),
    ("errno 28", "The save folder is full. Free some space and try again."),
    ("permission denied", "SaveZone cannot write to the save folder. Choose another folder."),
    ("errno 13", "SaveZone cannot write to the save folder. Choose another folder."),
    ("file name too long", "The file name would be too long for Windows. Pick a shorter title."),
    ("unsupported url", "This link is not supported."),
    ("is not a valid url", "This link is not supported."),
    ("unable to download webpage", "The site could not be reached. Check your connection and try again."),
    ("failed to resolve", "The site could not be reached. Check your connection and try again."),
    ("connection refused", "The site could not be reached. Check your connection and try again."),
    ("timed out", "The site took too long to answer. Try again."),
    ("http error 404", "The site says that link does not exist (HTTP 404). Check the link."),
    ("http error 410", "The site says that link was removed (HTTP 410)."),
    ("http error 403", "The site refused the download (HTTP 403). Try again later."),
    ("http error 429", "The site is limiting downloads right now (HTTP 429). Try again later."),
)


def public_download_error(exc: Exception) -> str:
    """Error text for the popup: plain English, never an internal block code."""
    text = str(exc)
    if ADULT_BLOCKED in text:
        return "This link is not allowed."
    lowered = text.lower()
    for needle, message in DOWNLOAD_ERROR_HINTS:
        if needle in lowered:
            return message
    code = classify_engine_error(text)
    if code:
        return code
    cleaned = re.sub(r"\x1b\[[0-9;]*m", "", text).strip()
    cleaned = re.sub(r"^ERROR:\s*", "", cleaned)
    cleaned = re.sub(r"^\[[^\]]+\]\s*[^\s:]*:\s*", "", cleaned)
    cleaned = " ".join(cleaned.split())
    return clean_engine_text(cleaned, 200) if cleaned else UNKNOWN_ERROR


SIGN_IN_REQUIRED = "SIGN_IN_REQUIRED"
SESSION_EXPIRED = "SESSION_EXPIRED"
UNKNOWN_ERROR = "UNKNOWN_ERROR"
DRM_PROTECTED = "DRM_PROTECTED"
AGE_RESTRICTED = "AGE_RESTRICTED"
LIVE_STREAM = "LIVE_STREAM"
NO_MEDIA = "NO_MEDIA"
PRIVATE_PLAYLIST = "PRIVATE_PLAYLIST"
NO_FFMPEG = "NO_FFMPEG"
RATE_LIMITED = "RATE_LIMITED"
PAGE_STALE = "PAGE_STALE"
STREAM_NO_AUDIO = "STREAM_NO_AUDIO"
STREAM_FAILED = "STREAM_FAILED"
INVALID_VIDEO_ID = "INVALID_VIDEO_ID"

SIGN_IN_REQUIRED_RE = re.compile(
    r"confirm you(?:'| a)re not a bot|sign in to confirm|use --cookies|"
    r"log ?in required|please log ?in|requires? (?:authentication|login)|"
    r"you need to sign in|account credentials",
    re.IGNORECASE,
)
_ENGINE_INTERNALS_RE = re.compile(
    r"--[a-z][a-z-]+|https?://\S+|traceback|yt_dlp|yt-dlp\.", re.IGNORECASE
)

# Failures with no fix on our side but with a sentence the user can act on.
# Order matters: the most specific cause wins before the generic sign-in check.
DRM_RE = re.compile(
    r"\bdrm\b|digital rights management|widevine|playready|"
    r"protected by (?:drm|copyright)",
    re.IGNORECASE,
)
AGE_RESTRICTED_RE = re.compile(
    r"age[- ]restrict|confirm your age|inappropriate for some users|"
    r"sign in to view this (?:video|content)",
    re.IGNORECASE,
)
PRIVATE_PLAYLIST_RE = re.compile(
    r"playlist (?:is|does not exist|unavailable|is private)|private playlist|"
    r"this playlist is private",
    re.IGNORECASE,
)
# Words that mean "this is not a finished video". Bare "live" is not enough:
# a finished broadcast's archive is a normal video, and calling it live is how
# a playable 57-minute recording was refused with a code about live streams.
LIVE_STREAM_RE = re.compile(
    r"\bis (?:currently )?live\b|"
    r"\blive (?:event|stream|broadcast)\b|"
    r"\bpremieres? in\b|"
    r"live stream recording is not available|"
    r"\bthis live event\b",
    re.IGNORECASE,
)

# What yt-dlp reports for a broadcast that is running, waiting, or just ended.
LIVE_STATUSES = ("is_live", "is_upcoming", "post_live")
NO_MEDIA_RE = re.compile(
    r"no video formats found|unsupported url|no media found|"
    r"there'?s no video|no downloadable (?:video|media)",
    re.IGNORECASE,
)
NO_FFMPEG_RE = re.compile(
    r"ffmpeg (?:is )?not (?:found|installed)|ffmpeg.*not installed|"
    r"you have requested merging of multiple formats",
    re.IGNORECASE,
)
RATE_LIMIT_RE = re.compile(
    r"http error 429|too many requests|rate.?limit", re.IGNORECASE
)
# YouTube's own wording when the player data it was handed is out of date.
PAGE_STALE_RE = re.compile(
    r"needs to be reloaded|reload the page|player response is stale",
    re.IGNORECASE,
)


def classify_engine_error(exc: BaseException | str) -> str | None:
    """A code for a failure the popup explains in the user's own words."""
    text = str(exc) or ""
    if DRM_RE.search(text):
        return DRM_PROTECTED
    if AGE_RESTRICTED_RE.search(text):
        return AGE_RESTRICTED
    if PRIVATE_PLAYLIST_RE.search(text):
        return PRIVATE_PLAYLIST
    if LIVE_STREAM_RE.search(text):
        return LIVE_STREAM
    if NO_FFMPEG_RE.search(text):
        return NO_FFMPEG
    if NO_MEDIA_RE.search(text):
        return NO_MEDIA
    if RATE_LIMIT_RE.search(text):
        return RATE_LIMITED
    if PAGE_STALE_RE.search(text):
        return PAGE_STALE
    if SIGN_IN_REQUIRED_RE.search(text):
        # A cookie file that is present but no longer accepted is an expired
        # session, not a signed-out browser: the fix is one button, not a
        # sign-in, so the popup must be able to say which.
        if session_cookies_present():
            return SESSION_EXPIRED
        return SIGN_IN_REQUIRED
    return None


def is_rate_limited(text: str) -> bool:
    return bool(RATE_LIMIT_RE.search(text or ""))


def clean_engine_text(text: str, limit: int = 160) -> str:
    """A short human line from an extractor message: no flags, no links."""
    cleaned = re.sub(r"\x1b\[[0-9;]*m", "", str(text or ""))
    cleaned = re.sub(r"^ERROR:\s*", "", cleaned.strip())
    cleaned = re.sub(r"^\[[^\]]+\]\s*[^\s:]*:\s*", "", cleaned)
    cleaned = re.sub(r"See\s+https?://\S+.*$", "", cleaned)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" .-")
    if not cleaned or _ENGINE_INTERNALS_RE.search(cleaned):
        return UNKNOWN_ERROR
    return cleaned[:limit]


def youtube_opts_for_client(client: str | None) -> dict:
    opts = get_ydl_common_opts()
    if client:
        opts["extractor_args"] = {"youtube": {"player_client": [client]}}
    return opts


def extract_youtube_info(video_id: str) -> tuple[dict, str | None]:
    """Formats for a YouTube video, walking the client chain until one answers.

    Returns (info, client_used). Raises the first error when every client
    fails, because the first is the most informative: a bot check, a private
    video, or a video that is gone.
    """
    chain = list(YOUTUBE_CLIENT_CHAIN)

    first_error: Exception | None = None
    url = f"https://www.youtube.com/watch?v={video_id}"
    for client in chain:
        try:
            with yt_dlp.YoutubeDL(youtube_opts_for_client(client)) as ydl:  # type: ignore[arg-type]
                info = ydl.extract_info(url, download=False)
            if info:
                return info, client
        except Exception as exc:  # noqa: BLE001 - try the next client
            if first_error is None:
                first_error = exc
    raise first_error or RuntimeError("Could not read this video")


def ensure_link_allowed(url: str) -> None:
    if is_adult_url(url):
        raise HTTPException(status_code=403, detail=ADULT_BLOCKED)


def adult_match_filter(info_dict, *, incomplete: bool = False):
    """yt-dlp match_filter: refuse adult media during the download itself."""
    if is_adult_result(info_dict):
        raise yt_dlp.utils.DownloadError(ADULT_BLOCKED)
    return None


def link_key_for_url(url: str) -> str:
    """Stable synthetic key for a link download (video_id slot)."""
    import hashlib
    return "link_" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class _RedirectCaptured(Exception):
    def __init__(self, url: str):
        super().__init__(url)
        self.url = url


class _CaptureRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Abort at the first redirect instead of following it: we want the
    Location, not the target's bytes (the target can be a media file)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        raise _RedirectCaptured(newurl)


def resolve_link_url(url: str) -> str:
    """Unwrap short links (lnkd.in, bit.ly, t.co, ...) to the final URL.

    Follows up to 5 redirect hops without ever downloading a body, no
    cookies, browser UA. yt-dlp extractors match the canonical URL much
    more reliably than a shortener hop. Falls back to the last URL that
    still worked when a hop fails.
    """
    opener = urllib.request.build_opener(_CaptureRedirectHandler())
    current = url
    for _ in range(5):
        try:
            req = urllib.request.Request(current, headers={"User-Agent": BROWSER_UA})
            with opener.open(req, timeout=10) as resp:
                final = resp.geturl() or current
            if not re.match(r"^https?://", final, flags=re.IGNORECASE):
                return current
            if is_private_host(host_of(final)):
                raise HTTPException(status_code=400, detail="Local network links are not allowed")
            return final
        except _RedirectCaptured as hop:
            if not re.match(r"^https?://", hop.url, flags=re.IGNORECASE):
                return current
            if is_private_host(host_of(hop.url)):
                raise HTTPException(status_code=400, detail="Local network links are not allowed")
            current = hop.url
        except Exception:
            return current
    return current


def is_transient_extract_error(exc: Exception) -> bool:
    """True when asking yt-dlp again could plausibly succeed.

    Anything unrecognised is retried once, which is what absorbs guest-page
    A/B flips and one-off extractor hiccups. A link that is gone, private,
    region-locked, unsupported or behind a bot check answers the same way
    every time: retrying only doubles the wait and replaces the real reason
    with the second attempt's copy of it.
    """
    message = str(exc).lower()
    permanent = (
        "video unavailable",
        "this video is unavailable",
        "private video",
        "members-only",
        "age-restricted",
        "not available in your country",
        "unsupported url",
        "is not a valid url",
        "sign in to confirm",
        "not a bot",
    )
    return not any(needle in message for needle in permanent)


def extract_link_info(url: str, use_session_cookies: bool = True) -> dict:
    """Extract info for a pasted link with one retry.

    Guest extraction from sites like LinkedIn is flaky (rate limits, A/B
    guest pages); one retry absorbs most transient failures without
    hiding systematic ones.
    """
    last_exc: Exception | None = None
    for attempt in (1, 2):
        try:
            with yt_dlp.YoutubeDL(
                get_ydl_common_opts(use_session_cookies=use_session_cookies)
            ) as ydl:  # type: ignore[arg-type]
                info = ydl.extract_info(url, download=False)
            if info is not None:
                return info
            last_exc = RuntimeError("Could not read this link")
        except Exception as exc:
            last_exc = exc
            # A link that is gone, private or unsupported answers the same way
            # every time: asking again only doubles the wait and replaces the
            # real reason with the second attempt's copy of it.
            if not is_transient_extract_error(exc):
                raise
        if attempt == 1:
            time.sleep(1)
    raise last_exc  # type: ignore[misc]


def extract_link_playlist_entries(
    url: str, use_session_cookies: bool = True
) -> tuple[str, list[dict]]:
    """Resolve a pasted playlist link into (title, entries), flat and fast.

    Flat means yt-dlp reports each entry's title and URL without resolving a
    format for every one of them, which is the difference between a second and
    a minute on a long playlist.
    """
    opts = {
        **get_ydl_common_opts(use_session_cookies=use_session_cookies),
        "noplaylist": False,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
        info = ydl.extract_info(url, download=False)
    if not info:
        return ("Playlist", [])
    title = str(info.get("title") or "Playlist")
    entries: list[dict] = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        entry_url = entry.get("url") or entry.get("webpage_url")
        if not entry_url or not str(entry_url).startswith("http"):
            continue
        entries.append({
            "url": str(entry_url),
            "video_id": str(entry.get("id") or ""),
            "title": str(entry.get("title") or "Media"),
            "duration": entry.get("duration"),
        })
    return (title, entries)


def record_download_output(dl_id: str, filename: str | None) -> None:
    if not filename:
        return

    try:
        resolved = Path(filename).resolve()
    except OSError:
        return

    with _downloads_lock:
        if dl_id not in ACTIVE_DOWNLOADS:
            return
        ACTIVE_DOWNLOADS[dl_id]["path"] = str(resolved)


def get_download_final_path(
    dl_id: str, fallback_filename: str | None, video_id: str
) -> Path:
    with _downloads_lock:
        tracked_path = ACTIVE_DOWNLOADS.get(dl_id, {}).get("path")

    if tracked_path:
        return Path(tracked_path).resolve()

    fallback_name = (
        ensure_basename_filename(fallback_filename)
        if fallback_filename
        else f"{video_id}.mp4"
    )
    return (SAVE_PATH / fallback_name).resolve()


# ---- Cookies from the browser session --------------------------------------
# The extension asks chrome.cookies for the site's cookies and posts them here.
# Nobody reads an encrypted database and nobody exports a file: this writes the
# Netscape file yt-dlp understands into the engine's own private folder.
SESSION_COOKIES_FILE_NAME = "session_cookies.txt"
SESSION_COOKIES_MAX_AGE_S = 60 * 60
YOUTUBE_AUTH_COOKIES = frozenset({
    "SID", "HSID", "SSID", "APISID", "SAPISID", "LOGIN_INFO",
    "__Secure-1PSID", "__Secure-3PSID",
    "__Secure-1PAPISID", "__Secure-3PAPISID",
})


class SessionCookiesRequest(BaseModel):
    site: str = "youtube.com"
    cookies: list[dict]


def session_cookies_path() -> Path:
    """The cookie file lives in the machine-local state folder, not settings."""
    return STATE_DIR / SESSION_COOKIES_FILE_NAME


def migrate_session_cookies() -> None:
    """Move a cookie file written by an older build out of the settings folder."""
    old = SETTINGS_DIR / SESSION_COOKIES_FILE_NAME
    new = session_cookies_path()
    if new.exists() or not old.is_file():
        return
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        os.replace(old, new)
        try:
            os.chmod(new, 0o600)
        except OSError:
            pass
    except OSError:
        pass


def session_cookie_sites() -> list[dict]:
    """Which sites the cookie file really holds.

    One file serves every site, so the popup names what is in it instead of
    assuming YouTube: a session saved for one site must never be shown as a
    YouTube sign-in.
    """
    path = session_cookies_path()
    if not path.is_file():
        return []
    counts: dict[str, int] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain = parts[0].lstrip(".").lower()
            if not domain:
                continue
            counts[domain] = counts.get(domain, 0) + 1
    except OSError:
        return []
    return [
        {"site": site, "cookies": count}
        for site, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


def session_cookies_present() -> bool:
    path = session_cookies_path()
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def netscape_line(cookie: dict, now: float) -> str | None:
    """One Netscape cookie line, or None when the cookie cannot be used."""
    name = str(cookie.get("name") or "").strip()
    domain = str(cookie.get("domain") or "").strip()
    if not name or not domain:
        return None
    host_only = bool(cookie.get("hostOnly", False))
    dom = domain if (host_only or domain.startswith(".")) else "." + domain
    expiry_raw = cookie.get("expirationDate")
    try:
        expiry = int(float(expiry_raw)) if expiry_raw else 0
    except (TypeError, ValueError):
        expiry = 0
    if expiry and expiry < now:
        return None
    return "\t".join([
        dom,
        "FALSE" if host_only else "TRUE",
        str(cookie.get("path") or "/") or "/",
        "TRUE" if cookie.get("secure") else "FALSE",
        str(expiry),
        name,
        str(cookie.get("value") or ""),
    ])


@app.post("/settings/session-cookies")
def save_session_cookies(
    body: SessionCookiesRequest, x_savezone_auth: str | None = Header(default=None)
):
    """Take cookies from the browser and write them where yt-dlp reads them."""
    require_auth(x_savezone_auth)
    if not body.cookies:
        raise HTTPException(status_code=400, detail="No cookies were sent")

    now = time.time()
    lines = [
        "# Netscape HTTP Cookie File",
        "# Written by SaveZone from this browser's own cookie store.",
        "",
    ]
    saved = 0
    signed_in = False
    for cookie in body.cookies:
        if str(cookie.get("name") or "") in YOUTUBE_AUTH_COOKIES:
            signed_in = True
        line = netscape_line(cookie, now)
        if line:
            lines.append(line)
            saved += 1
    if not saved:
        raise HTTPException(status_code=400, detail="None of those cookies could be used")

    path = session_cookies_path()
    # Keep other sites' cookies: one file serves every site, so posting this
    # site's cookies must replace only this site's lines, not the whole file.
    posted_domains = {
        str(c.get("domain") or "").lstrip(".").lower() for c in body.cookies
    }
    posted_domains.discard("")
    kept: list[str] = []
    if path.is_file():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 7:
                    continue
                dom = parts[0].lstrip(".").lower()
                if any(
                    dom == d or dom.endswith("." + d) or d.endswith("." + dom)
                    for d in posted_domains
                ):
                    continue  # this site is being refreshed
                kept.append(line)
        except OSError:
            kept = []
    if kept:
        lines.extend(kept)
        lines.append("")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not write the cookie file: {exc}")

    write_settings({
        "session_cookies_at": now,
        "session_cookies_site": body.site,
        "session_cookies_count": saved,
        "session_cookies_signed_in": signed_in,
    })
    return {"saved": saved, "signed_in": signed_in, "site": body.site}


@app.post("/settings/session-cookies/clear")
def clear_session_cookies(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    try:
        session_cookies_path().unlink()
    except OSError:
        pass
    write_settings({"session_cookies_at": 0, "session_cookies_signed_in": False})
    return {"status": "ok", "session": False}


@app.get("/settings/session-cookies")
def get_session_cookies(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    return session_cookies_status()


def session_cookies_status() -> dict:
    """What the popup and Diagnostics both need to know about the session."""
    data = read_settings()
    present = session_cookies_present()
    at = float(data.get("session_cookies_at") or 0)
    return {
        "session": present,
        "session_at": at,
        "session_stale": bool(present and (time.time() - at) > SESSION_COOKIES_MAX_AGE_S),
        "session_signed_in": bool(data.get("session_cookies_signed_in")),
        # Which site these cookies belong to, so the popup never presents a
        # session for one site as a YouTube sign-in.
        "session_site": str(data.get("session_cookies_site") or "") if present else "",
        "session_count": int(data.get("session_cookies_count") or 0) if present else 0,
        "session_sites": session_cookie_sites() if present else [],
    }


@app.get("/diagnostics")
def get_diagnostics(x_savezone_auth: str | None = Header(default=None)):
    """One answer with everything the Diagnostics panel shows.

    The panel exists because a failure the page could not explain turned into
    a loop of "fix it and try again": without the downloader version, the state
    of the JavaScript runtime, the clients that were tried and yt-dlp's own
    words, every guess costs him a round trip.
    """
    require_auth(x_savezone_auth)
    ytdlp_ver = getattr(yt_dlp.version, "__version__", "unknown")
    age = ytdlp_age_days(ytdlp_ver)
    cookies = session_cookies_status()
    return {
        "engine": {
            "version": f"{ENGINE_VERSION}-windows",
            "instance": ENGINE_INSTANCE_ID,
            "uptime_s": round(time.time() - ENGINE_STARTED_AT, 1),
            "mode": os.getenv("ENGINE_MODE", "manual"),
        },
        "ytdlp": {
            "version": ytdlp_ver,
            "age_days": age,
            "stale": bool(age is not None and age > YTDLP_STALE_AFTER_DAYS),
            "update": engine_updates.state_summary(),
        },
        # A runtime and the challenge scripts are what turn YouTube's signed
        # stream URLs on; without them the audio-only formats never appear.
        "javascript": js_runtime.describe(),
        "cookies": {
            "present": cookies["session"],
            "sites": cookies["session_sites"],
            "signed_in": cookies["session_signed_in"],
            "stale": cookies["session_stale"],
        },
        "clients": {
            "playback_attempts": [
                "+".join(clients) if clients else "default"
                for clients in PLAYBACK_CLIENT_ATTEMPTS
            ],
            "last_used": _last_playback_client,
        },
        "last_stream_failure": _last_stream_failure,
        "ffmpeg_ok": ffmpeg_available(),
    }


def ffmpeg_available() -> bool:
    try:
        return bool(FFMPEG_PATH) and os.path.exists(str(FFMPEG_PATH))
    except OSError:
        return False


def get_ydl_common_opts(
    pin_android: bool = False, use_session_cookies: bool = True
) -> dict:
    class _NullYdlLogger:
        def debug(self, _msg: str) -> None:
            return

        def warning(self, _msg: str) -> None:
            return

        def error(self, _msg: str) -> None:
            return

    opts = {
        "ffmpeg_location": FFMPEG_PATH,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _NullYdlLogger(),
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 3,
        "windowsfilenames": os.name == "nt",
        "trim_file_name": 150,
    }
    if use_session_cookies and session_cookies_present():
        # The one-button route: cookies the extension collected for us. A run
        # the user refused cookies for gets no cookiefile at all, so it cannot
        # read the saved session and cannot write its own cookies back into it.
        opts["cookiefile"] = str(session_cookies_path())
    if pin_android:
        # Only for playback: format 18 (the streaming source) comes from the
        # android client. Downloads and format listings must NOT pin clients —
        # YouTube's SABR experiment can strip android's DASH URLs entirely,
        # while the default clients negotiate full access.
        opts["extractor_args"] = {
            "youtube": {"player_client": ["android", "web"]}
        }
    # YouTube's JavaScript challenges produce the signed stream URLs, and since
    # 2025.11 they need a real JavaScript runtime plus the challenge scripts in
    # yt-dlp-ejs (https://github.com/yt-dlp/yt-dlp/wiki/ejs). Without them the
    # clients that hand over audio-only formats answer with an empty or
    # SABR-only list, and playback dies as "no playable audio" with nothing
    # pointing at the cause.
    runtimes = js_runtime.js_runtimes_opts()
    if runtimes:
        opts["js_runtimes"] = runtimes
    # remote_components makes yt-dlp fetch the scripts from GitHub when the
    # local package is missing. That is the same download the switch refuses,
    # so a refusal has to turn this path off too.
    if engine_updates.challenge_scripts_enabled():
        remote = js_runtime.remote_components_opts()
        if remote:
            opts["remote_components"] = remote
    return opts


@app.get("/ping")
async def ping():
    ytdlp_ver = getattr(yt_dlp.version, "__version__", "unknown")
    age = ytdlp_age_days(ytdlp_ver)
    update_state = engine_updates.state_summary()
    stale = bool(age is not None and age > YTDLP_STALE_AFTER_DAYS)
    latest = update_state.get("latest")
    if stale and latest and not engine_updates.is_newer(latest, ytdlp_ver):
        # Nothing newer can be installed on this Python: nagging is noise.
        stale = False
    return {"status": "ok", "mode": os.getenv("ENGINE_MODE", "manual"),
            "engine": "savezone", "instance": ENGINE_INSTANCE_ID,
            # Uptime is the other half of the identity proof: a restarted
            # engine is a young process, not just a new random string.
            "started_at": ENGINE_STARTED_AT,
            "uptime_s": round(time.time() - ENGINE_STARTED_AT, 1),
            "version": f"{ENGINE_VERSION}-windows", "ytdlp_version": ytdlp_ver,
            # An old downloader fails on whole classes of videos without
            # saying so; the popup reads these two fields and says it out loud.
            "ytdlp_age_days": age,
            "ytdlp_stale": stale,
            # What the updater is doing, so the popup can say "restart to
            # finish the update" instead of the version changing silently.
            "ytdlp_update": update_state,
            # A restart is on its way (an update landed or he asked for one):
            # the popup says so instead of showing a dead engine.
            "restart_pending": restart_pending(),
            # An update is being installed right now: the popup says so instead
            # of showing a slow engine that answers 503 to everything.
            "installing": install_in_progress(),
            # Without a supervisor the footer button cannot work; the popup
            # disables it and says why instead of failing when pressed.
            "supervised": is_supervised(),
            # Video downloads merge two streams; without ffmpeg they fail.
            # The popup says so before the attempt instead of after.
            "ffmpeg_ok": ffmpeg_available()}


def collect_and_dedupe_formats(info: dict) -> dict:
    """Build the deduplicated audio/video format lists from extracted info.

    Shared by /formats and /playlist/info (which uses the playlist's first
    video as a representative sample for quality choice).
    """
    all_formats: list = info.get("formats") or []
    audio_formats: list = []
    video_formats: list = []

    video_codec_pref = ["av01", "vp9", "vp09", "avc1", "h264"]
    audio_codec_pref = ["opus", "vorbis", "mp4a", "aac"]

    def video_codec_rank(vcodec: str) -> int:
        v = (vcodec or "").lower()
        for i, pref in enumerate(video_codec_pref):
            if pref in v:
                return i
        return 99

    def audio_codec_rank(acodec: str) -> int:
        a = (acodec or "").lower()
        for i, pref in enumerate(audio_codec_pref):
            if pref in a:
                return i
        return 99

    for fmt in all_formats:
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        filesize = fmt.get("filesize") or fmt.get("filesize_approx")
        height = fmt.get("height")
        width = fmt.get("width")
        format_id = fmt.get("format_id")
        ext = fmt.get("ext")
        fps = round(fmt.get("fps") or 0)

        # Sites like LinkedIn serve progressive mp4s with both codecs
        # unknown: neither branch below would keep them. Classify by
        # container when codec info is missing entirely.
        if vcodec is None and acodec is None and fmt.get("url"):
            container = (ext or "").lower()
            if container in ("mp4", "m4v", "mov", "webm", "mkv", "avi"):
                vcodec = "unknown"
                acodec = "unknown"
                height = 0
            elif container in ("mp3", "m4a", "aac", "opus", "ogg", "wav", "flac"):
                vcodec = "none"
                acodec = acodec or "unknown"

        if (vcodec == "none" or not vcodec) and (acodec != "none" and acodec):
            audio_formats.append(
                {
                    "format_id": format_id,
                    "ext": ext or "unknown",
                    "abr": round(fmt.get("abr", 0) or 0),
                    "filesize": filesize,
                    "acodec": acodec,
                    "language": fmt.get("language"),
                    "codec_rank": audio_codec_rank(acodec),
                    "quality_label": f"{round(fmt.get('abr', 0) or 0)} kbps",
                }
            )
        elif (vcodec != "none" and vcodec) and (height or vcodec == "unknown"):
            video_formats.append(
                {
                    "format_id": format_id,
                    "ext": ext or "mp4",
                    "resolution": f"{height}p" if height else "unknown",
                    "height": height,
                    "width": width,
                    "filesize": filesize,
                    "fps": fps,
                    "vcodec": vcodec,
                    "codec_rank": video_codec_rank(vcodec),
                    "has_audio": bool(acodec and acodec != "none"),
                    "quality_label": (
                        f"{height}p" + (f" {fps}fps" if fps else "")
                        if height
                        else (
                            f"{round(fmt.get('tbr') or 0)} kbps"
                            if fmt.get("tbr")
                            else (fmt.get("format_note") or f"Video ({ext or 'mp4'})")
                        )
                    ),
                }
            )

    audio_formats = sorted(
        audio_formats, key=lambda item: item["abr"], reverse=True
    )
    video_formats = sorted(
        video_formats,
        key=lambda item: (item["height"], item["fps"] or 0),
        reverse=True,
    )

    def dedupe_audio(formats: list[dict]) -> list[dict]:
        seen: dict[tuple, dict] = {}
        for fmt in formats:
            # Bucket per language too, so a dubbed track is never merged
            # away against the original-language track of similar bitrate.
            bucket = (fmt.get("language") or "", round(fmt["abr"] / 32) * 32)
            if (
                bucket not in seen
                or fmt["codec_rank"] < seen[bucket]["codec_rank"]
            ):
                seen[bucket] = fmt
        return sorted(seen.values(), key=lambda item: item["abr"], reverse=True)

    def dedupe_video(formats: list[dict]) -> list[dict]:
        seen: dict[int, dict] = {}
        for fmt in formats:
            height = fmt["height"]
            if height not in seen:
                seen[height] = fmt
            else:
                existing = seen[height]
                if fmt["codec_rank"] < existing["codec_rank"]:
                    seen[height] = fmt
                elif fmt["codec_rank"] == existing["codec_rank"] and (
                    fmt["fps"] or 0
                ) > (existing["fps"] or 0):
                    seen[height] = fmt
        return sorted(
            seen.values(), key=lambda item: item["height"], reverse=True
        )

    return {
        "title": info.get("title", "YouTube Video"),
        "audio_formats": dedupe_audio(audio_formats),
        "audio_formats_all": audio_formats,
        "audio_languages": list_audio_languages(audio_formats),
        "video_formats": dedupe_video(video_formats),
        "video_formats_all": video_formats,
    }


# Every route that runs yt-dlp. The install window closes all of them, and
# tests/test_install_window.py fails if a route that touches yt-dlp is missing
# from this set.
YTDLP_ROUTES = frozenset({
    "/formats/{video_id}",
    "/link/formats",
    "/link/start",
    "/start_download/{video_id}",
    "/playlist/start",
    "/link/playlist/start",
    "/stream/{video_id}",
    "/audio/{video_id}",
    "/playlist/info",
    "/subtitles/{video_id}",
    "/downloads/{dl_id}/resume",
    "/playlist/batches/{batch_id}/resume",
})


# The routes that must keep answering while the install window is closed:
# reading the installed version is not running yt-dlp, and the popup needs them
# to show what is happening.
ALWAYS_OPEN_ROUTES = frozenset({"/ping", "/diagnostics", "/downloads/status"})

_INSTALL_WINDOW_PATHS = tuple(
    re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", path) + "$") for path in YTDLP_ROUTES
)


@app.middleware("http")
async def install_window_middleware(request: Request, call_next):
    """503 for every yt-dlp route while the files are being swapped.

    It runs before validation and auth, so a route with a missing parameter
    still answers "installing", not "422".
    """
    if install_in_progress():
        path = request.url.path.rstrip("/") or "/"
        if path not in ALWAYS_OPEN_ROUTES and any(
            pattern.match(path) for pattern in _INSTALL_WINDOW_PATHS
        ):
            return JSONResponse(
                status_code=503,
                content={"detail": "SaveZone is installing the downloader update. Try again in a moment."},
            )
    return await call_next(request)


# Playback and the download panel ask YouTube the same question about the same
# video, and an extraction costs seconds. The stream answer carries the full
# format list, so /formats reuses it instead of extracting again.
_formats_cache: dict[str, dict] = {}
_formats_cache_lock = threading.Lock()
FORMATS_CACHE_TTL_SECONDS = 3600
FORMATS_CACHE_MAX_ENTRIES = 32


def remember_formats(video_id: str, data: dict) -> None:
    with _formats_cache_lock:
        _formats_cache[video_id] = {"data": data, "ts": time.time()}
        while len(_formats_cache) > FORMATS_CACHE_MAX_ENTRIES:
            oldest = min(_formats_cache, key=lambda key: _formats_cache[key]["ts"])
            del _formats_cache[oldest]


def cached_formats(video_id: str) -> dict | None:
    with _formats_cache_lock:
        entry = _formats_cache.get(video_id)
        if not entry:
            return None
        if time.time() - entry["ts"] > FORMATS_CACHE_TTL_SECONDS:
            del _formats_cache[video_id]
            return None
        return entry["data"]


@app.get("/formats/{video_id}")
def get_formats(
    video_id: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)
    refuse_during_install()
    video_id = sanitize_video_id(video_id)

    cached = cached_formats(video_id)
    if cached is not None:
        return cached
    try:
        info, _client = extract_youtube_info(video_id)
        data = collect_and_dedupe_formats(info)
        remember_formats(video_id, data)
        return data
    except Exception as exc:
        raise HTTPException(status_code=400, detail=public_download_error(exc))


@app.get("/downloads/status")
async def get_downloads_status(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)

    with _downloads_lock:
        active_list = []
        historical_keys = []

        for dl_id, download in list(ACTIVE_DOWNLOADS.items()):
            if download.get("state") in TERMINAL_DOWNLOAD_STATES:
                historical_keys.append((dl_id, download.get("completedTime", 0)))
            active_list.append(download.copy())

        if len(historical_keys) > 20:
            historical_keys.sort(key=lambda item: item[1])
            excess = len(historical_keys) - 20
            for key, _ in historical_keys[:excess]:
                del ACTIVE_DOWNLOADS[key]
                active_list = [
                    download for download in active_list if download.get("id") != key
                ]

    return {"downloads": active_list}


@app.get("/downloads/clear_history")
async def clear_download_history(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)

    with _downloads_lock:
        for dl_id, download in list(ACTIVE_DOWNLOADS.items()):
            if download.get("state") in TERMINAL_DOWNLOAD_STATES:
                del ACTIVE_DOWNLOADS[dl_id]
    return {"status": "success"}


# ── restarting itself ────────────────────────────────────────────────────
# A restart is never allowed to cut a download in half: the request waits for
# the queue to drain, then exits with the code the launcher treats as planned.
_restart_lock = threading.Lock()
_restart_requested = threading.Event()
# Asked for is not the same as going: while a download drains, links keep
# working. The gate closes only once the engine has decided to leave.
_restart_going = threading.Event()
_restart_reason: list[str] = []
_restart_watcher_started = False


def active_download_count() -> int:
    """Downloads that are working right now, i.e. not safe to cut.

    A paused download is deliberately not counted. It never finishes, so
    waiting on it would leave the engine saying "restarting" for ever. It also
    cannot survive a restart - the queue lives in memory - so a restart closes
    it as cancelled instead of pretending it will continue afterwards.
    """
    with _downloads_lock:
        return sum(
            1 for download in ACTIVE_DOWNLOADS.values()
            if download.get("state") not in TERMINAL_DOWNLOAD_STATES
            and download.get("state") != "paused"
        )


# ── the install window ───────────────────────────────────────────────────
# An update is installed at the next engine start, before any yt-dlp work is
# served: that is the one moment with no playback and no download by
# definition, so nothing has to be counted and nothing has to be interrupted
# mid-session. While the files are being swapped, every entry point that would
# run yt-dlp answers 503 instead of working against a half-swapped install.
# /ping, the downloads status and the diagnostics stay open, because the popup
# needs them to show what is happening.
_install_lock = threading.Lock()
_install_in_progress = False


def install_in_progress() -> bool:
    with _install_lock:
        return _install_in_progress


def _set_install_in_progress(value: bool) -> None:
    global _install_in_progress
    with _install_lock:
        _install_in_progress = value


def refuse_during_install() -> None:
    """503 for anything that would run yt-dlp while the files are swapped."""
    if install_in_progress():
        raise HTTPException(
            status_code=503,
            detail="SaveZone is installing the downloader update. Try again in a moment.",
        )


def preflight_marker_path():
    """The file a running pre-flight install holds open."""
    return engine_updates.settings_dir() / "installing"


def preflight_marker_is_stale(marker) -> bool:
    """Is this install marker from a run that was killed?

    An unreadable marker, one with no timestamp, or one older than the longest
    possible install is not an install in progress.
    """
    try:
        lines = marker.read_text(encoding="utf-8").splitlines()
        taken_at = float(lines[1].strip()) if len(lines) > 1 else 0
    except (OSError, ValueError, IndexError):
        return True
    return not taken_at or (time.time() - taken_at) > engine_updates.INSTALL_LOCK_STALE_SECONDS


def watch_preflight_install() -> bool:
    """Close the yt-dlp routes while a pre-flight install is still running.

    The launchers run the install before starting the engine, so normally there
    is nothing to watch. This covers the case of a second start while the first
    is still installing: the new process serves /ping and the popup, and
    answers 503 to anything that would load yt-dlp until the marker is gone.
    """
    marker = preflight_marker_path()
    if not marker.exists():
        return False
    if preflight_marker_is_stale(marker):
        # A marker from a run that was killed is not an install in progress.
        try:
            marker.unlink()
        except OSError:
            pass
        return False
    _set_install_in_progress(True)
    logger = logging.getLogger("uvicorn.error")
    logger.info("An install is already running; yt-dlp routes are closed until it ends")

    def wait_for_it() -> None:
        # The install can die after this watcher starts (Ctrl+C, Task Manager),
        # and then nobody removes the marker. Age it out here too.
        while marker.exists():
            if preflight_marker_is_stale(marker):
                try:
                    marker.unlink()
                except OSError:
                    pass
                break
            time.sleep(1)
        _set_install_in_progress(False)
        logger.info("The install finished; yt-dlp routes are open again")

    threading.Thread(target=wait_for_it, name="savezone-install-watch", daemon=True).start()
    return True


def running_under_pytest() -> bool:
    """The test suite imports this app dozens of times; it must not install.

    Every lifespan starts the challenge-script thread, and under pytest that
    means a leaked thread and a pip run per test. The suite disables it here
    rather than in each test.
    """
    return "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))


def launcher_advice() -> str:
    """The sentence that names this platform's launcher, not Windows' everywhere."""
    launcher = "launchers/windows/START_SaveZone.cmd" if os.name == "nt" else "./launchers/linux/run_engine.sh"
    return (
        "SaveZone was started without its launcher, so it cannot restart itself. "
        f"Start it with {launcher}."
    )


def is_supervised() -> bool:
    """True when a launcher is watching this process.

    Both launchers (windows_supervisor.py and run_engine.sh) export
    SAVEZONE_SUPERVISED=1 for the child they start and bring it back after a
    planned exit. A direct `uvicorn server:app` exports nothing, so a restart
    there would simply end the engine with nothing to bring it back: it must
    report the pending update and stay up instead.
    """
    return os.environ.get("SAVEZONE_SUPERVISED") == "1"


def refuse_if_restarting() -> None:
    """No new work in the moment between "leave now" and the process leaving.

    A press that is still draining a download is not that moment: refusing
    there would turn "a download is running" into "links are broken" for as
    long as the download lasts.
    """
    if restart_going():
        raise HTTPException(
            status_code=409,
            detail="The engine is restarting to install an update. Try again in a moment.",
        )


def _close_paused_downloads() -> int:
    """Close paused rows when a restart is accepted.

    Paused work never blocks the restart - it is not work in progress - and it
    cannot survive one either: the queue lives in memory. Marking it cancelled
    here means the popup shows a closed row instead of a ghost that can never
    move again.
    """
    closed = 0
    with _downloads_lock:
        for download in ACTIVE_DOWNLOADS.values():
            if download.get("state") == "paused":
                download["state"] = "cancelled"
                download["action"] = "cancelled"
                download["speed"] = "Cancelled"
                closed += 1
    if closed:
        logging.getLogger("uvicorn.error").info(
            "Restart accepted: %s paused download(s) closed", closed
        )
    return closed


def request_engine_restart(reason: str = "requested") -> dict:
    """Restart the engine because someone pressed the button.

    The press is the only thing that starts this: nothing about an update
    restarts the engine, and playback is not counted. What it will not do is
    destroy a download, so a drain waits for the ones that are working and
    leaves when the last finishes. With no supervisor nothing is recorded and
    nothing exits: the process must not leave into a void.
    """
    global _restart_watcher_started
    logger = logging.getLogger("uvicorn.error")
    if not is_supervised():
        # An unsupervised engine can never restart: nothing would bring it back.
        # So it does not record a request either, and keeps serving normally.
        logger.info(
            "Restart requested (%s) but nothing supervises this engine; staying up", reason
        )
        return {
            "status": "pending",
            "supervised": False,
            "downloads": active_download_count(),
            "reason": reason,
        }
    # A working download is drained, not destroyed: paused, finished,
    # cancelled, error and already_exists are not work in progress and never
    # hold this up. Playback is not counted at all - the button says playback
    # stops, and pressing it is a choice.
    _close_paused_downloads()
    with _restart_lock:
        if not _restart_requested.is_set():
            _restart_reason.append(reason)
        _restart_requested.set()
    downloads = active_download_count()
    logger.info(
        "Restart requested (%s); %s",
        reason,
        f"waiting for {downloads} download(s) to finish" if downloads else "leaving now",
    )
    threading.Thread(target=_drain_then_restart, name="savezone-restart", daemon=True).start()
    return {
        "status": "waiting" if downloads else "restarting",
        "supervised": True,
        "downloads": downloads,
        "reason": _restart_reason[-1] if _restart_reason else reason,
    }


def _drain_then_restart() -> None:
    """Wait for the downloads that are working, then leave.

    Started only by a press, and it watches downloads only. Nothing about an
    update starts this, and nothing about playback holds it up.
    """
    logger = logging.getLogger("uvicorn.error")
    waiting_since = time.time()
    last_note = 0.0
    while active_download_count():
        now = time.time()
        if now - last_note >= 60:
            last_note = now
            logger.info(
                "Restart waiting: %s download(s) still running (%ss)",
                active_download_count(),
                int(now - waiting_since),
            )
        time.sleep(1)
    _restart_going.set()
    _exit_for_restart()


def _exit_for_restart() -> None:
    """Leave the way the launcher expects, once the answer has gone out."""
    time.sleep(0.2)
    try:
        engine_restart.note_restart(
            STATE_DIR, (_restart_reason[-1] if _restart_reason else "requested")
        )
    except Exception:  # noqa: BLE001 - a restart is not worth losing over this
        pass
    try:
        logging.shutdown()
    except Exception:  # noqa: BLE001
        pass
    os._exit(engine_restart.RESTART_EXIT_CODE)


def restart_pending() -> bool:
    """A restart has been asked for: it is waiting or it is on its way out."""
    return _restart_requested.is_set()


def restart_going() -> bool:
    """The engine is leaving right now: files are about to be swapped."""
    return _restart_going.is_set()


@app.post("/engine/restart")
async def engine_restart_endpoint(
    body: dict | None = None,
    x_savezone_auth: str | None = Header(default=None),
):
    """Restart the engine without a CMD window.

    Answers straight away; the process exits once the download queue is empty,
    and the launcher brings it back.
    """
    require_auth(x_savezone_auth)
    if not is_supervised():
        # Without a launcher, a restart is a shutdown with nothing to bring the
        # engine back. Say so instead of exiting.
        raise HTTPException(
            status_code=409,
            detail=launcher_advice(),
        )
    reason = ""
    if isinstance(body, dict):
        reason = str(body.get("reason") or "")
    return request_engine_restart(reason or "from the popup")


def shutdown_active_downloads() -> None:
    # Mark in-flight downloads as cancelled so workers can stop promptly.
    with _downloads_lock:
        now = time.time()
        for download in ACTIVE_DOWNLOADS.values():
            if download.get("state") in TERMINAL_DOWNLOAD_STATES:
                continue
            download["action"] = "cancelled"
            download["state"] = "cancelled"
            download["completedTime"] = now
            download["speed"] = "Stopped"


_playlist_info_cache: dict[str, dict] = {}
_playlist_info_cache_lock = threading.Lock()
PLAYLIST_INFO_TTL_SECONDS = 3600


@app.get("/playlist/info")
def playlist_info(
    playlist_id: str,
    refresh: bool = False,
    x_savezone_auth: str | None = Header(default=None),
):
    """Resolve title + count + a representative format list so the popup
    can offer quality choice with estimated sizes.

    ONE extraction: resolve only the first playlist entry in full
    (non-flat, playlist_items="1") — it carries the formats — while
    playlist_count reports the total. Falls back to a flat extraction
    when the count is missing. Served from cache until it expires OR
    the client passes refresh=true (explicit re-resolve).
    """
    require_auth(x_savezone_auth)
    refuse_during_install()
    playlist_id = sanitize_playlist_id(playlist_id)

    if not refresh:
        with _playlist_info_cache_lock:
            cached = _playlist_info_cache.get(playlist_id)
            if cached and (time.time() - cached["ts"]) < PLAYLIST_INFO_TTL_SECONDS:
                return cached["payload"]

    title: str | None = None
    count: int | None = None
    first_info: dict | None = None
    try:
        opts = {
            **get_ydl_common_opts(),
            "noplaylist": False,
            "skip_download": True,
            "playlist_items": "1",
        }
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
            info = ydl.extract_info(
                f"https://www.youtube.com/playlist?list={playlist_id}",
                download=False,
            )
        if info and info.get("_type") == "playlist":
            title = info.get("title")
            count = info.get("playlist_count")
            entries = info.get("entries") or []
            first_info = entries[0] if entries else None
    except Exception:
        pass  # fall through to the flat fallback below

    if not count:
        # Rare: playlist_count missing — fall back to a flat extraction
        # (fully resolves the entry list just for the count).
        try:
            flat_title, flat_entries = extract_playlist_entries(playlist_id)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        title = title or flat_title
        count = len(flat_entries)

    formats_payload: dict = {}
    if first_info:
        try:
            formats_payload = collect_and_dedupe_formats(first_info)
        except Exception:
            formats_payload = {}

    payload = {
        "title": title or f"Playlist {playlist_id}",
        "count": count or 0,
        "first_video_id": (first_info or {}).get("id"),
        "audio_formats": formats_payload.get("audio_formats", []),
        "video_formats": formats_payload.get("video_formats", []),
    }
    with _playlist_info_cache_lock:
        _playlist_info_cache[playlist_id] = {
            "payload": payload, "ts": time.time()
        }
        _prune_expired(
            _playlist_info_cache, time.time(), PLAYLIST_INFO_TTL_SECONDS, "ts", PLAYLIST_CACHE_MAX_ENTRIES
        )
    return payload


@app.get("/reveal")
async def reveal_file(path: str, x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)

    target_path = ensure_within_save_path(path)
    if not target_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    # Batch folders are revealable even though they aren't tracked files.
    with _batches_lock:
        is_batch_dir = any(b["dir"] == str(target_path) for b in PLAYLIST_BATCHES.values())
    if not is_batch_dir and not is_tracked_completed_path(target_path):
        raise HTTPException(
            status_code=403, detail="Path is not a tracked completed download"
        )

    # Reveal batch folders themselves; files reveal their parent folder.
    folder = target_path if target_path.is_dir() else target_path.parent
    if os.name == "nt":
        os.startfile(folder)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])
    return {"status": "ok"}


@app.get("/settings/save_path")
async def get_save_path(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    return {"save_path": str(SAVE_PATH)}


@app.post("/settings/save_path")
async def set_save_path(
    body: SavePathRequest, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)
    global SAVE_PATH

    try:
        clean_path = resolve_save_path(body.path)
        if clean_path.is_dir():
            set_save_path_internal(clean_path)
            return {"status": "ok", "save_path": str(clean_path)}

        clean_path.mkdir(parents=True, exist_ok=True)
        set_save_path_internal(clean_path)
        return {"status": "ok", "save_path": str(clean_path)}
    except Exception as exc:
        traceback.print_exc()
        return {"status": "error", "message": f"Invalid path: {str(exc)}"}


_picker_lock = threading.Lock()

_WIN_PICKER_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$u32def = @'
using System;
using System.Runtime.InteropServices;
public static class U32 {
  [DllImport("user32.dll")] static extern bool SetForegroundWindow(System.IntPtr hWnd);
  [DllImport("user32.dll")] static extern bool BringWindowToTop(System.IntPtr hWnd);
  [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(int dwProcessId);
  [DllImport("user32.dll")] static extern System.IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(System.IntPtr hWnd, out uint lpdwProcessId);
  [DllImport("user32.dll")] static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  public static void ForceForeground(System.IntPtr h) {
    AllowSetForegroundWindow(-1);
    System.IntPtr fore = GetForegroundWindow();
    uint proc;
    uint foreThread = fore == System.IntPtr.Zero ? 0 : GetWindowThreadProcessId(fore, out proc);
    uint cur = GetCurrentThreadId();
    bool attached = foreThread != 0 && foreThread != cur && AttachThreadInput(cur, foreThread, true);
    BringWindowToTop(h);
    SetForegroundWindow(h);
    if (attached) AttachThreadInput(cur, foreThread, false);
  }
}
'@
Add-Type -TypeDefinition $u32def
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.FormBorderStyle = 'None'
$owner.StartPosition = 'CenterScreen'
$owner.Size = New-Object System.Drawing.Size(1, 1)
$owner.Opacity = 0
$owner.Show()
[U32]::ForceForeground($owner.Handle)
$owner.Activate()
$dlg = New-Object System.Windows.Forms.FolderBrowserDialog
$dlg.Description = 'Choose the folder where SaveZone saves downloads'
$dlg.ShowNewFolderButton = $true
$start = $env:SAVEZONE_PICK_INITIAL
if ($start -and (Test-Path -LiteralPath $start)) { $dlg.SelectedPath = $start }
if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath }
$owner.Close()
$owner.Dispose()
"""

_TK_PICKER_PY = (
    "import os,sys\n"
    "import tkinter as tk\n"
    "from tkinter import filedialog\n"
    "r=tk.Tk(); r.withdraw(); r.attributes('-topmost',True)\n"
    "p=filedialog.askdirectory(initialdir=os.environ.get('SAVEZONE_PICK_INITIAL') or None, mustexist=False)\n"
    "sys.stdout.buffer.write((p or '').encode('utf-8'))\n"
)


def folder_picker_command() -> list[str] | None:
    override = os.environ.get("SAVEZONE_PICKER_CMD")
    if override and os.environ.get("SAVEZONE_PICKER_ALLOW") == "1":
        try:
            cmd = json.loads(override)
            if isinstance(cmd, list) and all(isinstance(x, str) for x in cmd):
                return cmd
        except ValueError:
            return None
    if os.name == "nt":
        encoded = base64.b64encode(_WIN_PICKER_PS.encode("utf-16-le")).decode("ascii")
        return [
            "powershell.exe", "-NoLogo", "-NoProfile", "-STA",
            "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded,
        ]
    return [sys.executable, "-c", _TK_PICKER_PY]


def run_folder_picker(initial: str) -> tuple[str, str]:
    """Return (state, value): chosen|cancelled|unavailable|busy."""
    cmd = folder_picker_command()
    if not cmd:
        return "unavailable", "No folder dialog is available"
    if not _picker_lock.acquire(blocking=False):
        return "busy", "A folder window is already open"
    try:
        env = {**os.environ, "SAVEZONE_PICK_INITIAL": initial}
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        try:
            proc = subprocess.run(
                cmd, capture_output=True, timeout=900, env=env, **kwargs
            )
        except subprocess.TimeoutExpired:
            return "cancelled", ""
        except OSError as exc:
            return "unavailable", str(exc)
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0 and not out:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            return "unavailable", err[-300:] or "The folder window could not open"
        out = out.splitlines()[-1].strip() if out else ""
        return ("chosen", out) if out else ("cancelled", "")
    finally:
        _picker_lock.release()


@app.post("/settings/pick_folder")
def pick_folder(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    state, value = run_folder_picker(str(SAVE_PATH))
    if state != "chosen":
        return {"status": state, "message": value, "save_path": str(SAVE_PATH)}
    try:
        chosen = resolve_save_path(value)
        chosen.mkdir(parents=True, exist_ok=True)
        if not chosen.is_dir():
            return {"status": "error", "message": "Not a folder", "save_path": str(SAVE_PATH)}
        set_save_path_internal(chosen)
        return {"status": "ok", "save_path": str(chosen)}
    except Exception as exc:
        return {"status": "error", "message": f"Invalid folder: {exc}", "save_path": str(SAVE_PATH)}


@app.get("/settings/subtitles")
async def get_subtitles_setting(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    return get_subtitle_settings()


@app.post("/settings/subtitles")
async def set_subtitles_setting(
    body: SubtitleSettingsRequest, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)
    update: dict = {}
    if body.enabled is not None:
        update["subtitles_enabled"] = bool(body.enabled)
    if body.langs is not None:
        langs = parse_langs(body.langs)
        if not langs:
            raise HTTPException(status_code=400, detail="Use language codes such as ar,en")
        update["subtitle_langs"] = ",".join(langs)
    if update:
        write_settings(update)
    return {"status": "ok", **get_subtitle_settings()}


_subtitle_cache: dict[str, dict] = {}
_subtitle_cache_lock = threading.Lock()


def fetch_subtitle_json(url: str) -> dict:
    if not url.startswith("https://"):
        raise ValueError("Unsupported caption URL")
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    )
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
        raw = resp.read(8_000_000 + 1)
    if len(raw) > 8_000_000:
        raise ValueError("Caption file is too large")
    return json.loads(raw.decode("utf-8", errors="replace"))


def pick_caption_track(info: dict, langs: list[str]) -> tuple[dict | None, str, bool]:
    """Choose the best json3 track. Manual captions beat automatic ones."""
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    for lang in langs:
        for source, is_auto in ((manual, False), (auto, True)):
            keys = [k for k in source if k == lang or k.startswith(lang + "-")]
            keys.sort(key=lambda k: (k != lang, "-orig" not in k, len(k)))
            for key in keys:
                for fmt in source[key] or []:
                    if fmt.get("ext") == "json3" and fmt.get("url"):
                        return fmt, key, is_auto
    return None, "", False


def parse_json3_cues(data: dict) -> list[dict]:
    cues: list[dict] = []
    for ev in data.get("events") or []:
        segs = ev.get("segs")
        if not segs:
            continue
        text = "".join(str(seg.get("utf8", "")) for seg in segs)
        text = " ".join(text.split())
        if not text:
            continue
        start = float(ev.get("tStartMs", 0)) / 1000.0
        dur = float(ev.get("dDurationMs", 0)) / 1000.0
        cues.append({"start": round(start, 3), "end": round(start + max(dur, 0.5), 3), "text": text})
    cues.sort(key=lambda c: c["start"])
    for i in range(len(cues) - 1):  # no overlap, so the player shows one line
        if cues[i]["end"] > cues[i + 1]["start"]:
            cues[i]["end"] = cues[i + 1]["start"]
    return [c for c in cues if c["end"] > c["start"]]


@app.get("/subtitles/{video_id}")
def get_subtitles(
    video_id: str,
    lang: str = "",
    x_savezone_auth: str | None = Header(default=None),
):
    require_auth(x_savezone_auth)
    refuse_during_install()
    video_id = sanitize_video_id(video_id)
    langs = parse_langs(lang) or parse_langs(get_subtitle_settings()["langs"])
    cache_key = f"{video_id}:{','.join(langs)}"
    with _subtitle_cache_lock:
        cached = _subtitle_cache.get(cache_key)
    if cached:
        return cached
    try:
        with yt_dlp.YoutubeDL(get_ydl_common_opts()) as ydl:  # type: ignore[arg-type]
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        track, key, is_auto = pick_caption_track(info, langs)
        if track is None:
            available = sorted(set((info.get("subtitles") or {}).keys()) | set(
                k for k in (info.get("automatic_captions") or {}) if k.endswith("-orig")))
            raise HTTPException(
                status_code=404,
                detail="No captions in: " + ", ".join(langs)
                + ((". Available: " + ", ".join(available[:8])) if available else ""),
            )
        cues = parse_json3_cues(fetch_subtitle_json(track["url"]))
        if not cues:
            raise HTTPException(status_code=404, detail="The caption track is empty")
        result = {"lang": key, "auto": is_auto, "cues": cues}
        with _subtitle_cache_lock:
            if len(_subtitle_cache) > 20:
                _subtitle_cache.clear()
            _subtitle_cache[cache_key] = result
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Caption lookup failed for %s: %s", video_id, exc)
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/check_file_exists")
async def check_file_exists(
    filename: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)

    safe_filename = ensure_basename_filename(filename)
    final_path = SAVE_PATH / safe_filename
    exists = final_path.exists()

    if exists:
        base, ext = os.path.splitext(safe_filename)
        counter = 1
        while True:
            new_name = f"{base}_old{counter}{ext}"
            if not (SAVE_PATH / new_name).exists():
                break
            counter += 1
        return {"exists": True, "new_filename": f"{base}_old{counter}{ext}"}
    return {"exists": False}


def make_download_hooks(dl_id: str):
    """Progress/postprocessor hooks updating ACTIVE_DOWNLOADS[dl_id]."""

    def progress_hook(data: dict) -> None:
        with _downloads_lock:
            if ACTIVE_DOWNLOADS.get(dl_id, {}).get("action") in ["paused", "cancelled"]:
                raise ValueError("User Halted")

        record_download_output(dl_id, data.get("filename"))

        if data["status"] == "downloading":
            total_bytes = (
                data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            )
            downloaded = data.get("downloaded_bytes", 0)
            percent = (
                round((downloaded / total_bytes) * 100, 1) if total_bytes > 0 else 0
            )
            raw_speed = data.get("_speed_str", "0 B/s")
            clean_speed = re.sub(
                r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", raw_speed
            ).strip()

            with _downloads_lock:
                entry = ACTIVE_DOWNLOADS.get(dl_id)
                if entry is None:
                    return
                is_merged_check = entry.get("is_merged", False)
                if is_merged_check:
                    stream_num = entry.get("_stream_count", 1)
                    if stream_num == 1:
                        entry["phase"] = "1/3 Downloading video..."
                    elif stream_num == 2:
                        entry["phase"] = "2/3 Downloading audio..."

                entry.update(
                    {
                        "percent": percent,
                        "received": downloaded,
                        "totalBytes": total_bytes,
                        "speed": clean_speed,
                        "state": "in_progress",
                        "tmpfilename": data.get("tmpfilename"),
                    }
                )

        elif data["status"] == "finished":
            record_download_output(dl_id, data.get("filename"))
            with _downloads_lock:
                entry = ACTIVE_DOWNLOADS.get(dl_id)
                if entry is None:
                    return
                is_merged_now = entry.get("is_merged", False)
                stream_num = entry.get("_stream_count", 1)
                if is_merged_now:
                    if stream_num == 1:
                        entry["phase"] = "Video done - waiting for audio..."
                        entry["speed"] = "1/3 Complete"
                        entry["_stream_count"] = stream_num + 1
                    else:
                        entry["phase"] = "3/3 Audio done - merging..."
                        time.sleep(1)

                total_bytes = entry.get("totalBytes") or 0
                downloaded = entry.get("received") or 0
                if total_bytes > 0:
                    percent = round((downloaded / total_bytes) * 100, 1)
                    entry["percent"] = max(percent, 99)
                entry["speed"] = "Finalizing..."

        elif data["status"] == "error":
            with _downloads_lock:
                entry = ACTIVE_DOWNLOADS.get(dl_id)
                if entry is not None:
                    entry.update(
                        {"state": "error", "completedTime": time.time()}
                    )

    def postprocessor_hook(data: dict) -> None:
        if data["status"] == "started":
            with _downloads_lock:
                entry = ACTIVE_DOWNLOADS.get(dl_id)
                if entry is None:
                    return
                if data.get("postprocessor") == "Merger":
                    entry.update({"speed": "Merging Video + Audio..."})
                else:
                    entry.update({"speed": "Finalizing..."})

    return progress_hook, postprocessor_hook


def begin_download_entry(
    video_id: str,
    format_id: str | None,
    safe_filename: str | None,
    output_dir: Path | None = None,
    batch_id: str | None = None,
    source_url: str | None = None,
) -> tuple[str, bool]:
    """Register a download in ACTIVE_DOWNLOADS (with _old rename if the
    target file already exists). Returns (dl_id, renamed_old)."""
    out_dir = output_dir or SAVE_PATH
    dl_id = str(uuid.uuid4())
    renamed_old = False
    renamed_path = None

    if safe_filename:
        final_path = out_dir / safe_filename
        if final_path.exists():
            base, ext = os.path.splitext(safe_filename)
            counter = 1
            while True:
                new_name = f"{base}_old{counter}{ext}"
                new_path = out_dir / new_name
                if new_path.exists():
                    counter += 1
                    continue
                try:
                    final_path.rename(new_path)
                    renamed_old = True
                    renamed_path = new_path
                    break
                except OSError:
                    counter += 1
                    if counter > 100:
                        raise HTTPException(
                            status_code=500, detail="Could not find available filename"
                        )

    is_merged = ("+" in format_id or "bestaudio" in format_id) if format_id else False
    if safe_filename:
        default_name = safe_filename
    elif source_url:
        base = urlsplit(source_url).path.rstrip("/").rsplit("/", 1)[-1] or "Download"
        default_name = f"Link_{base}"[:120]
    else:
        default_name = f"YouTube_Video_{video_id}"
    dl_entry = {
        "id": dl_id,
        "name": default_name,
        "percent": 0,
        "received": 0,
        "totalBytes": 0,
        "speed": "Starting..." if not is_merged else "Waiting for download...",
        "state": "in_progress",
        "startTime": time.time(),
        "completedTime": None,
        "path": None,
        "tmpfilename": None,
        "action": "running",
        "req_video_id": video_id,
        "req_format_id": format_id,
        "req_filename": safe_filename,
        "req_source_url": source_url,
        "is_merged": is_merged,
        "phase": None,
        "_stream_count": 1,
    }
    if batch_id:
        dl_entry["batch_id"] = batch_id

    if renamed_old and renamed_path:
        old_dl_id = str(uuid.uuid4())
        with _downloads_lock:
            ACTIVE_DOWNLOADS[old_dl_id] = {
                "id": old_dl_id,
                "name": renamed_path.name,
                "percent": 100,
                "received": renamed_path.stat().st_size,
                "totalBytes": renamed_path.stat().st_size,
                "speed": "System",
                "state": "already_exists",
                "startTime": time.time(),
                "completedTime": time.time(),
                "path": str(renamed_path.resolve()),
                "req_video_id": video_id,
                "req_format_id": format_id,
                "req_filename": safe_filename,
            }

    with _downloads_lock:
        ACTIVE_DOWNLOADS[dl_id] = dl_entry
    return dl_id, renamed_old


def run_single_download(
    dl_id: str,
    video_id: str,
    format_id: str | None,
    safe_filename: str | None,
    output_dir: Path | None = None,
    source_url: str | None = None,
    use_session_cookies: bool = True,
) -> str:
    """Download one video synchronously (blocks the calling thread).

    Used by both /start_download (in its own thread) and the playlist
    batch worker. Returns the download's final state:
    finished | error | paused | cancelled.
    """
    out_dir = output_dir or SAVE_PATH
    progress_hook, postprocessor_hook = make_download_hooks(dl_id)
    # YouTube downloads target the watch URL; any-link downloads target the
    # pasted URL. The itag-18 fallback is YouTube-only — generic sites get
    # "best" as the fallback instead.
    target_url = source_url or f"https://www.youtube.com/watch?v={video_id}"
    fallback_fmt = "best" if source_url else "18"

    # Try the user's requested format first (works again with current
    # yt-dlp). If YouTube tightens access again (the PO-token arms race),
    # fall back to the always-accessible muxed progressive format (18):
    # audio requests get the track extracted to m4a via ffmpeg.
    AUDIO_ITAGS = {
        "139", "140", "141", "249", "250", "251",
        "256", "258", "598", "599", "600", "602", "603",
    }
    requested_ext = os.path.splitext(safe_filename or "")[1].lower()
    is_audio_request = requested_ext in {".m4a", ".opus"} or (
        format_id
        and all(
            part == "bestaudio" or part in AUDIO_ITAGS
            for part in format_id.split("+")
        )
    )
    mode = "audio" if is_audio_request else "video"

    # "Best audio" is not one format. Asking for m4a first keeps the file
    # playable in any player; opus/webm stays as the fallback for videos that
    # have nothing else. A specific itag from the table is left alone.
    if format_id == "bestaudio":
        # Audio stays audio: a video file in answer to an audio request is a
        # silent lie about what he asked for.
        format_id = "bestaudio[ext=m4a]/bestaudio"

    def build_opts(fmt: str, with_subs: bool = True) -> dict:
        opts = {
            **get_ydl_common_opts(
                pin_android=(fmt == "18" and not source_url),
                use_session_cookies=use_session_cookies,
            ),
            "format": fmt,
            "outtmpl": str(out_dir / "%(title)s.%(ext)s"),
            "quiet": True,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "merge_output_format": "mp4",
        }
        if safe_filename:
            base, _ext = os.path.splitext(safe_filename)
            opts["outtmpl"] = str(out_dir / f"{base}.%(ext)s")
        if source_url:
            # Link downloads: refuse adult media at extraction time too, so a
            # mirror or a redirect that slips past the URL check still fails.
            opts["match_filter"] = adult_match_filter
        # Every audio request ends as audio. The selector prefers an
        # audio-only stream, but a source that only offers a complete file
        # (a direct MP4, an itag-18 fallback) is downloaded and its audio
        # track extracted, so an audio request never saves a video.
        if mode == "audio":
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "m4a",
                    "preferredquality": "0",
                }
            ]
        sub_cfg = get_subtitle_settings()
        if sub_cfg["enabled"] and with_subs:
            # Sidecar .srt files next to the download. A failed caption fetch
            # makes yt-dlp raise, so the loop below retries without subtitles.
            opts.update(
                writesubtitles=True,
                writeautomaticsub=True,
                subtitleslangs=sub_cfg["langs"].split(","),
                subtitlesformat="srt/vtt/best",
            )
            opts["postprocessors"] = list(opts.get("postprocessors", [])) + [
                {"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"}
            ]
        return opts

    def attempt_download() -> Exception | None:
        last_error: Exception | None = None
        subs_on = get_subtitle_settings()["enabled"]
        for fmt in (format_id or "best", fallback_fmt):
            for with_subs in ((True, False) if subs_on else (False,)):
                try:
                    with yt_dlp.YoutubeDL(build_opts(fmt, with_subs)) as ydl:  # type: ignore[arg-type]
                        ydl.download([target_url])
                    last_error = None
                    break
                except ValueError:
                    raise  # user halted — do not retry
                except Exception as exc:
                    if ADULT_BLOCKED in str(exc):
                        raise  # blocked on purpose — retrying cannot help
                    last_error = exc
                    with _downloads_lock:
                        entry = ACTIVE_DOWNLOADS.get(dl_id)
                        if entry is not None:
                            entry["phase"] = (
                                "Subtitles unavailable — saving without them..."
                                if with_subs and subs_on
                                else "Format unavailable — falling back..."
                            )
            if last_error is None:
                break
        if last_error is not None and not source_url:
            # Every client refused so far: walk the token-free clients
            # explicitly. None (yt-dlp's default) was already tried above.
            for client in YOUTUBE_CLIENT_CHAIN:
                if client is None:
                    continue
                try:
                    opts = build_opts(format_id or "best", False)
                    opts["extractor_args"] = {"youtube": {"player_client": [client]}}
                    with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
                        ydl.download([target_url])
                    last_error = None
                    break
                except ValueError:
                    raise  # user halted
                except Exception as exc:  # noqa: BLE001 - next client
                    if ADULT_BLOCKED in str(exc):
                        raise
                    last_error = exc
        return last_error

    try:
        last_error = attempt_download()
        if last_error is not None and is_rate_limited(str(last_error)):
            # One wait and one retry: a 429 is a "not now", not a "no".
            with _downloads_lock:
                entry = ACTIVE_DOWNLOADS.get(dl_id)
                if entry is not None:
                    entry["phase"] = (
                        "The site is limiting downloads - waiting 20 seconds..."
                    )
                    entry["state"] = "in_progress"
            time.sleep(RATE_LIMIT_RETRY_DELAY_S)
            stopped = False
            with _downloads_lock:
                entry = ACTIVE_DOWNLOADS.get(dl_id)
                if entry is not None and entry.get("action") in ("paused", "cancelled"):
                    stopped = True
            if not stopped:
                last_error = attempt_download()
        if last_error is not None:
            raise last_error

        with _downloads_lock:
            should_finalize = ACTIVE_DOWNLOADS.get(dl_id, {}).get("action") not in [
                "paused",
                "cancelled",
            ]

        if should_finalize:
            # Resolve the final output path outside the lock to avoid nested lock acquisition.
            final_path = get_download_final_path(dl_id, safe_filename, video_id)
            if mode == "audio" and safe_filename and not final_path.exists():
                # Audio extraction may change the extension (e.g. .webm
                # requested → .m4a extracted); try the known candidates.
                base, _ext = os.path.splitext(safe_filename)
                for cand_ext in (".m4a", ".mp4", ".webm", ".opus"):
                    candidate = out_dir / f"{base}{cand_ext}"
                    if candidate.exists():
                        final_path = candidate
                        break
            final_size = final_path.stat().st_size if final_path.exists() else 0

        with _downloads_lock:
            if ACTIVE_DOWNLOADS.get(dl_id, {}).get("action") not in [
                "paused",
                "cancelled",
            ]:
                ACTIVE_DOWNLOADS[dl_id]["path"] = str(final_path)
                ACTIVE_DOWNLOADS[dl_id].update(
                    {
                        "percent": 100,
                        "state": "finished",
                        "completedTime": time.time(),
                        "speed": "Done",
                        "totalBytes": final_size,
                        "name": final_path.name,
                    }
                )
    except ValueError as exc:
        if str(exc) != "User Halted":
            with _downloads_lock:
                ACTIVE_DOWNLOADS[dl_id].update(
                    {
                        "state": "error",
                        "error": public_download_error(exc),
                        "completedTime": time.time(),
                    }
                )
    except Exception as exc:
        with _downloads_lock:
            ACTIVE_DOWNLOADS[dl_id].update(
                {"state": "error", "error": public_download_error(exc), "completedTime": time.time()}
            )
    finally:
        with _downloads_lock:
            entry = ACTIVE_DOWNLOADS.get(dl_id, {})
            if entry.get("action") == "paused":
                entry.update({"state": "paused", "speed": "Paused"})
            elif entry.get("action") == "cancelled":
                entry.update(
                    {"state": "cancelled", "completedTime": time.time()}
                )
                tmp = entry.get("tmpfilename")
                if tmp and os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass

    with _downloads_lock:
        return ACTIVE_DOWNLOADS.get(dl_id, {}).get("state", "error")


@app.get("/link/formats")
def get_link_formats(
    url: str, cookies: int = 1, x_savezone_auth: str | None = Header(default=None)
):
    """Format listing for any yt-dlp-supported link (not only YouTube).

    ``cookies=0`` lists the formats without the saved browser session: the
    popup sends it when the user refused permission for that site, so the
    listing cannot quietly use cookies he said no to.
    """
    require_auth(x_savezone_auth)
    refuse_during_install()
    refuse_if_restarting()
    url = sanitize_link_url(url)
    ensure_link_allowed(url)
    url = resolve_link_url(url)
    ensure_link_allowed(url)

    try:
        info = extract_link_info(url, use_session_cookies=bool(cookies))
    except Exception as exc:
        # One path for every failure: the plain sentence when there is one, the
        # code the popup translates when there is not, never the raw line.
        raise HTTPException(status_code=400, detail=public_download_error(exc))

    if is_adult_result(info):
        raise HTTPException(status_code=403, detail=ADULT_BLOCKED)

    if info is None:
        raise HTTPException(status_code=400, detail="Could not read this link")
    if info.get("_type") == "playlist":
        # A pasted playlist link is a batch, the same as a playlist page: the
        # popup lists it and offers the same quality picker and progress.
        try:
            pl_title, pl_entries = extract_link_playlist_entries(
                url, use_session_cookies=bool(cookies)
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=public_download_error(exc))
        if not pl_entries:
            raise HTTPException(status_code=400, detail="Playlist is empty or private")
        first_formats: dict = {}
        try:
            first_info = extract_link_info(
                pl_entries[0]["url"], use_session_cookies=bool(cookies)
            )
            if is_adult_result(first_info):
                raise HTTPException(status_code=403, detail=ADULT_BLOCKED)
            first_formats = collect_and_dedupe_formats(first_info)
        except HTTPException:
            raise
        except Exception:
            first_formats = {}
        return {
            "type": "playlist",
            "title": pl_title or info.get("title") or "Playlist",
            "count": len(pl_entries),
            "extractor": info.get("extractor_key") or info.get("extractor"),
            "entries": [
                {"title": e["title"], "url": e["url"], "duration": e["duration"]}
                for e in pl_entries[:MAX_PLAYLIST_SIZE]
            ],
            "audio_formats": first_formats.get("audio_formats", []),
            "video_formats": first_formats.get("video_formats", []),
            "audio_formats_all": first_formats.get("audio_formats_all", []),
            "video_formats_all": first_formats.get("video_formats_all", []),
        }

    result = collect_and_dedupe_formats(info)
    result["title"] = info.get("title") or "Media"
    result["extractor"] = info.get("extractor_key") or info.get("extractor")
    result["duration"] = info.get("duration")
    result["thumbnail"] = info.get("thumbnail")
    result["webpage_url"] = info.get("webpage_url") or url
    return result


def find_duplicate_download(
    video_id: str, source_url: str | None, format_id: str | None
) -> str | None:
    """The id of an identical download already running, so a second click
    does not download the same thing twice (and rename the first file)."""
    with _downloads_lock:
        for dl in ACTIVE_DOWNLOADS.values():
            if dl.get("state") not in ("in_progress", "paused"):
                continue
            if format_id and dl.get("req_format_id") != format_id:
                continue
            if source_url:
                if dl.get("req_source_url") == source_url:
                    return dl.get("id")
            elif dl.get("req_video_id") == video_id and not dl.get("req_source_url"):
                return dl.get("id")
    return None


@app.get("/link/start")
def start_link_download(
    url: str,
    format_id: str | None = None,
    filename: str | None = None,
    cookies: int = 1,
    x_savezone_auth: str | None = Header(default=None),
):
    """Start a download for any yt-dlp-supported link.

    ``cookies=0`` is the refusal path: no cookiefile is loaded for this run, so
    neither the saved session nor cookies the run itself receives touch it.
    """
    require_auth(x_savezone_auth)
    refuse_during_install()
    refuse_if_restarting()
    url = sanitize_link_url(url)
    ensure_link_allowed(url)
    url = resolve_link_url(url)
    ensure_link_allowed(url)
    safe_filename = ensure_basename_filename(filename) if filename else None

    duplicate = find_duplicate_download(link_key_for_url(url), url, format_id)
    if duplicate:
        return {"status": "already_queued", "download_id": duplicate,
                "duplicate": True, "renamed_old": False}

    key = link_key_for_url(url)
    dl_id, renamed_old = begin_download_entry(
        key, format_id, safe_filename, source_url=url
    )

    def download_task() -> None:
        run_single_download(
            dl_id, key, format_id, safe_filename, source_url=url,
            use_session_cookies=bool(cookies),
        )

    threading.Thread(target=download_task, daemon=True).start()
    return {"status": "downloading", "download_id": dl_id, "renamed_old": renamed_old}


@app.get("/start_download/{video_id}")
async def start_download(
    video_id: str,
    format_id: str | None = None,
    filename: str | None = None,
    x_savezone_auth: str | None = Header(default=None),
):
    require_auth(x_savezone_auth)
    refuse_during_install()
    duplicate = find_duplicate_download(video_id, None, format_id)
    if duplicate:
        return {"status": "already_queued", "download_id": duplicate,
                "duplicate": True, "renamed_old": False}
    video_id = sanitize_video_id(video_id)
    safe_filename = ensure_basename_filename(filename) if filename else None

    dl_id, renamed_old = begin_download_entry(video_id, format_id, safe_filename)

    def download_task() -> None:
        run_single_download(dl_id, video_id, format_id, safe_filename)

    threading.Thread(target=download_task, daemon=True).start()
    return {"status": "downloading", "download_id": dl_id, "renamed_old": renamed_old}


def sanitize_playlist_id(playlist_id: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{10,100}", playlist_id or ""):
        raise HTTPException(status_code=400, detail="Invalid playlist id")
    return playlist_id


def sanitize_dir_name(name: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (name or "").strip())
    clean = re.sub(r"\s+", " ", clean).strip(" .")
    clean = (clean or "Playlist")[:80].rstrip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", clean):
        clean = "_" + clean
    return clean


def extract_playlist_entries(
    playlist_id: str, start: int | None = None, end: int | None = None
) -> tuple[str, list[dict]]:
    """Resolve a playlist's title + entries (in order) with a flat
    extraction — fast, no per-video downloads."""
    opts = {
        **get_ydl_common_opts(),
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    if start is not None or end is not None:
        opts["playlist_items"] = f"{start or 1}:{end or ''}"
    with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
        info = ydl.extract_info(
            f"https://www.youtube.com/playlist?list={playlist_id}", download=False
        )
    if info is None or info.get("_type") not in ("playlist", None):
        raise HTTPException(status_code=400, detail="Playlist not found")
    title = info.get("title") or f"Playlist {playlist_id}"
    entries = []
    for entry in info.get("entries") or []:
        video_id = entry.get("id")
        if not video_id:
            continue
        entries.append(
            {"video_id": video_id, "title": entry.get("title") or video_id}
        )
    return title, entries


def _prune_finished_batches() -> None:
    finished = sorted(
        (b for b in PLAYLIST_BATCHES.values() if b["state"] in BATCH_TERMINAL_STATES),
        key=lambda b: b.get("completed_at") or 0,
    )
    for batch in finished[: max(0, len(finished) - MAX_FINISHED_BATCHES)]:
        PLAYLIST_BATCHES.pop(batch["id"], None)


# A format id or selector we are willing to hand to yt-dlp. Ids are
# "137", "137+140", "hls-720" or "best"; anything with shell-ish or
# whitespace characters is not one, and is dropped rather than passed on.
FORMAT_SELECTOR_RE = re.compile(r"^[A-Za-z0-9_.:+\-\[\]=<>!/ ]{1,120}$")


def sanitize_format_selector(value: str | None) -> str | None:
    """The selector when it is one, else None (the caller uses the default)."""
    text = (value or "").strip()
    if not text or not FORMAT_SELECTOR_RE.fullmatch(text):
        return None
    return text


def _spec_value(spec, name: str):
    """One field of a FormatSpec, whether it is the model or a plain dict."""
    if spec is None:
        return None
    if isinstance(spec, dict):
        return spec.get(name)
    return getattr(spec, name, None)


def _video_selector(spec) -> str:
    """A video selector every entry can satisfy.

    ``bestvideo[height<=H]+bestaudio`` gives the picked height when an entry
    has it and the closest it does have otherwise; the trailing ``/best``
    covers an entry with only a single muxed file (no separate audio stream).
    """
    height = int(_spec_value(spec, "height") or 0)
    if height:
        return (
            f"bestvideo[height<={height}]+bestaudio/"
            f"best[height<={height}]/"
            "bestvideo+bestaudio/best"
        )
    return "bestvideo+bestaudio/best"


def _audio_selector(spec) -> str:
    """An audio selector every entry can satisfy with an audio-only stream.

    m4a/AAC first for compatibility, then any audio-only stream at or under
    the picked bitrate, then any audio-only stream at all. It deliberately
    stops at audio-only: a batch that saves a video file in answer to an
    audio request is the bug the last round fixed. An entry with no
    audio-only stream is still covered — run_single_download falls back to a
    complete file and extracts its track to m4a, so the saved file is audio
    either way.
    """
    abr = int(_spec_value(spec, "abr") or 0)
    chain = []
    if abr:
        chain += [f"bestaudio[ext=m4a][abr<={abr}]", f"bestaudio[abr<={abr}]"]
    chain += ["bestaudio[ext=m4a]", "bestaudio"]
    return "/".join(chain)


def batch_format_selector(
    kind: str, format_id: str | None, format_spec=None
) -> str:
    """The yt-dlp selector one batch item downloads with.

    A batch asks many entries for one quality, and they do not all have the
    same formats: one has no audio-only stream, one stops at 480p, one is a
    single muxed file. So the request is the picked format id FIRST (the
    exact thing that was offered, when the entry has it) and then a selector
    built from the quality itself, which every entry can satisfy. yt-dlp walks
    the ``/`` alternatives in order, so this degrades per entry instead of
    failing the entry.
    """
    exact = sanitize_format_selector(format_id)
    tolerant = (
        _audio_selector(format_spec)
        if kind == "audio"
        else _video_selector(format_spec)
    )
    if exact and exact not in tolerant:
        return f"{exact}/{tolerant}"
    return tolerant


def playlist_batch_worker(batch_id: str) -> None:
    """Sequentially download every entry of a batch into its own folder.

    Sequential on purpose: parallel downloads throttle (verified the hard
    way), and one failing video must never kill the batch.
    Pause semantics: stops BEFORE the next video (the current one
    finishes); cancel halts the current video immediately.
    """
    with _batches_lock:
        batch = PLAYLIST_BATCHES.get(batch_id)
    if batch is None:
        return

    entries = batch["entries"]
    width = len(str(len(entries)))
    # Audio batches prefer m4a/AAC for compatibility — matching what the
    # single-download "Best" picks — falling back to opus if a video has
    # no m4a stream. (Plain "bestaudio" grabs opus/webm instead.)
    # The selector is built once for the batch but written so every entry can
    # satisfy it: the entries of one playlist do not share one format list.
    fmt = batch_format_selector(
        batch["kind"], batch["format_id"], batch.get("format_spec")
    )
    ext = ".m4a" if batch["kind"] == "audio" else ".mp4"
    batch_dir = Path(batch["dir"])

    for index, entry in enumerate(entries):
        # Between-items gate: wait while paused, stop when cancelled.
        while True:
            with _batches_lock:
                state = batch["state"]
            if state == "cancelled":
                with _batches_lock:
                    for pending in entries[index:]:
                        if pending["status"] == "pending":
                            pending["status"] = "skipped"
                    _recalculate_batch_stats(batch)
                    batch["completed_at"] = time.time()
                return
            if state == "paused":
                time.sleep(0.5)
                continue
            break

        num = str(index + 1).zfill(width)
        safe_filename = ensure_basename_filename(
            f"{num} - {entry['title']}{ext}"
        )
        dl_id, _renamed = begin_download_entry(
            entry["video_id"], fmt, safe_filename, output_dir=batch_dir,
            batch_id=batch_id, source_url=entry.get("source_url"),
        )
        with _batches_lock:
            entry["status"] = "downloading"
            entry["dl_id"] = dl_id

        final_state = run_single_download(
            dl_id, entry["video_id"], fmt, safe_filename, output_dir=batch_dir,
            source_url=entry.get("source_url"),
            use_session_cookies=batch.get("use_session_cookies", True),
        )

        with _downloads_lock:
            dl_error = ACTIVE_DOWNLOADS.get(dl_id, {}).get("error")
        with _batches_lock:
            if final_state == "finished":
                entry["status"] = "done"
            elif final_state == "cancelled":
                entry["status"] = "cancelled"
                for pending in entries[index + 1:]:
                    if pending["status"] == "pending":
                        pending["status"] = "skipped"
            else:
                entry["status"] = "error"
                entry["error"] = dl_error or final_state or "download failed"
            _recalculate_batch_stats(batch)

        if final_state == "cancelled":
            with _batches_lock:
                batch["state"] = "cancelled"
                batch["completed_at"] = time.time()
            return

        if index < len(entries) - 1:
            # YouTube's guest rate limit is the reason for the longer pause.
            is_youtube = not batch.get("source_url")
            time.sleep(
                BATCH_INTER_ITEM_YOUTUBE_DELAY_S if is_youtube
                else BATCH_INTER_ITEM_DELAY_S
            )

    with _batches_lock:
        batch["state"] = "finished"
        batch["completed_at"] = time.time()
        _prune_finished_batches()


def _recalculate_batch_stats(batch: dict) -> None:
    stats = {"done": 0, "failed": 0, "total": len(batch["entries"])}
    for entry in batch["entries"]:
        if entry["status"] == "done":
            stats["done"] += 1
        elif entry["status"] == "error":
            stats["failed"] += 1
    batch["stats"] = stats


@app.post("/playlist/start")
async def playlist_start(
    body: PlaylistStartRequest,
    x_savezone_auth: str | None = Header(default=None),
):
    require_auth(x_savezone_auth)
    refuse_during_install()
    refuse_if_restarting()
    playlist_id = sanitize_playlist_id(body.playlist_id)
    if body.kind not in ("audio", "video"):
        raise HTTPException(status_code=400, detail="kind must be audio or video")

    with _batches_lock:
        for existing in PLAYLIST_BATCHES.values():
            if existing["playlist_id"] == playlist_id and existing[
                "state"
            ] not in BATCH_TERMINAL_STATES:
                raise HTTPException(
                    status_code=409,
                    detail="A batch for this playlist is already running",
                )

    is_mix = playlist_id.upper().startswith("RD")
    end = body.end
    mix_capped = False
    if is_mix and (end is None or end > MIX_MAX_ITEMS):
        end = MIX_MAX_ITEMS
        mix_capped = True

    try:
        title, entries = extract_playlist_entries(
            playlist_id, body.start, end
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not entries:
        raise HTTPException(status_code=400, detail="Playlist is empty or private")
    if len(entries) > MAX_PLAYLIST_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"Playlist has {len(entries)} videos (max {MAX_PLAYLIST_SIZE})",
        )

    batch_dir = SAVE_PATH / sanitize_dir_name(title)
    try:
        batch_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Cannot create folder: {exc}")

    batch_id = str(uuid.uuid4())
    batch = {
        "id": batch_id,
        "playlist_id": playlist_id,
        "title": title,
        "kind": body.kind,
        "format_id": sanitize_format_selector(body.format_id),
        # The quality, not one entry's format id, so the worker can ask every
        # entry for it and each one answers with the closest it has.
        "format_spec": body.format_spec.model_dump() if body.format_spec else None,
        "state": "running",
        "dir": str(batch_dir),
        "entries": [
            {"video_id": e["video_id"], "title": e["title"], "status": "pending",
             "dl_id": None, "error": None}
            for e in entries
        ],
        "stats": {"done": 0, "failed": 0, "total": len(entries)},
        "created_at": time.time(),
        "completed_at": None,
    }
    with _batches_lock:
        PLAYLIST_BATCHES[batch_id] = batch

    threading.Thread(
        target=playlist_batch_worker, args=(batch_id,), daemon=True
    ).start()
    return {"batch_id": batch_id, "total": len(entries), "title": title,
            "is_mix": is_mix, "capped": mix_capped,
            "cap": MIX_MAX_ITEMS if mix_capped else None}


@app.post("/link/playlist/start")
def start_link_playlist(
    body: LinkPlaylistStartRequest,
    x_savezone_auth: str | None = Header(default=None),
):
    """Download a pasted playlist link as a batch, entry by entry.

    Same batch machinery as a playlist page: its own folder, sequential
    downloads, per-entry state. The cookie decision the popup made at the
    Fetch click travels with the batch, so a refused site stays cookie-free.
    """
    require_auth(x_savezone_auth)
    refuse_during_install()
    if body.kind not in ("audio", "video"):
        raise HTTPException(status_code=400, detail="kind must be audio or video")
    url = sanitize_link_url(body.url)
    ensure_link_allowed(url)
    url = resolve_link_url(url)
    ensure_link_allowed(url)

    key = link_key_for_url(url)
    playlist_key = f"link:{key}"
    with _batches_lock:
        for existing in PLAYLIST_BATCHES.values():
            if existing.get("playlist_id") == playlist_key and existing[
                "state"
            ] not in BATCH_TERMINAL_STATES:
                raise HTTPException(
                    status_code=409,
                    detail="A batch for this playlist is already running",
                )

    try:
        title, entries = extract_link_playlist_entries(
            url, use_session_cookies=bool(body.cookies)
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=public_download_error(exc))

    if body.start or body.end:
        start = max(1, body.start or 1)
        end = body.end or len(entries)
        entries = entries[start - 1:end]

    if not entries:
        raise HTTPException(status_code=400, detail="Playlist is empty or private")
    if len(entries) > MAX_PLAYLIST_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"Playlist has {len(entries)} videos (max {MAX_PLAYLIST_SIZE})",
        )

    batch_dir = SAVE_PATH / sanitize_dir_name(title)
    try:
        batch_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Cannot create folder: {exc}")

    batch_id = str(uuid.uuid4())
    batch = {
        "id": batch_id,
        "playlist_id": playlist_key,
        "title": title,
        "kind": body.kind,
        "format_id": sanitize_format_selector(body.format_id),
        "format_spec": body.format_spec.model_dump() if body.format_spec else None,
        "state": "running",
        "dir": str(batch_dir),
        "source_url": url,
        "use_session_cookies": bool(body.cookies),
        "entries": [
            {"video_id": e["video_id"] or e["url"], "title": e["title"],
             "source_url": e["url"], "status": "pending",
             "dl_id": None, "error": None}
            for e in entries
        ],
        "stats": {"done": 0, "failed": 0, "total": len(entries)},
        "created_at": time.time(),
        "completed_at": None,
    }
    with _batches_lock:
        PLAYLIST_BATCHES[batch_id] = batch

    threading.Thread(
        target=playlist_batch_worker, args=(batch_id,), daemon=True
    ).start()
    return {"batch_id": batch_id, "total": len(entries), "title": title,
            "is_mix": False, "capped": False, "cap": None}


@app.get("/playlist/batches")
async def playlist_batches(x_savezone_auth: str | None = Header(default=None)):
    require_auth(x_savezone_auth)
    with _batches_lock:
        _prune_finished_batches()
        batches = [
            {
                k: v[k]
                for k in (
                    "id", "playlist_id", "title", "kind", "state", "stats",
                    "dir", "created_at", "completed_at",
                )
            }
            | {"entries": [dict(e) for e in v["entries"]]}
            for v in PLAYLIST_BATCHES.values()
        ]
    # Newest first, active batches on top.
    batches.sort(key=lambda b: (b["state"] in BATCH_TERMINAL_STATES,
                                -(b["created_at"] or 0)))
    return {"batches": batches}


@app.post("/playlist/batches/{batch_id}/cancel")
async def playlist_batch_cancel(
    batch_id: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)
    with _batches_lock:
        batch = PLAYLIST_BATCHES.get(batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail="Batch not found")
        if batch["state"] in BATCH_TERMINAL_STATES:
            return {"status": "already_finished"}
        batch["state"] = "cancelled"
        # Halt the current video immediately via its progress hook.
        current_dl = next(
            (e["dl_id"] for e in batch["entries"] if e["status"] == "downloading"),
            None,
        )
    if current_dl:
        with _downloads_lock:
            dl = ACTIVE_DOWNLOADS.get(current_dl)
            if dl is not None and dl.get("action") not in ("cancelled",):
                dl["action"] = "cancelled"
    return {"status": "cancelled"}


@app.post("/playlist/batches/{batch_id}/pause")
async def playlist_batch_pause(
    batch_id: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)
    with _batches_lock:
        batch = PLAYLIST_BATCHES.get(batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail="Batch not found")
        if batch["state"] not in ("running",):
            raise HTTPException(status_code=400, detail=f"Batch is {batch['state']}")
        batch["state"] = "paused"
    # The current video finishes; the worker waits before the next one.
    return {"status": "paused"}


@app.post("/playlist/batches/{batch_id}/resume")
async def playlist_batch_resume(
    batch_id: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)
    refuse_during_install()
    with _batches_lock:
        batch = PLAYLIST_BATCHES.get(batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail="Batch not found")
        if batch["state"] != "paused":
            raise HTTPException(status_code=400, detail=f"Batch is {batch['state']}")
        batch["state"] = "running"
    return {"status": "running"}


@app.get("/downloads/{dl_id}/pause")
async def pause_download(
    dl_id: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)

    with _downloads_lock:
        if (
            dl_id in ACTIVE_DOWNLOADS
            and ACTIVE_DOWNLOADS[dl_id]["state"] == "in_progress"
        ):
            ACTIVE_DOWNLOADS[dl_id]["action"] = "paused"
            ACTIVE_DOWNLOADS[dl_id]["state"] = "paused"
            return {"status": "success"}
    raise HTTPException(status_code=400, detail="Invalid download or state")


@app.get("/downloads/{dl_id}/resume")
async def resume_download(
    dl_id: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)
    refuse_during_install()

    with _downloads_lock:
        if dl_id not in ACTIVE_DOWNLOADS or ACTIVE_DOWNLOADS[dl_id]["state"] not in [
            "paused",
            "error",
        ]:
            raise HTTPException(status_code=400, detail="Invalid download or state")

        download = ACTIVE_DOWNLOADS[dl_id].copy()
        ACTIVE_DOWNLOADS[dl_id]["action"] = "running"
        ACTIVE_DOWNLOADS[dl_id]["state"] = "in_progress"

    def progress_hook(data: dict) -> None:
        with _downloads_lock:
            if ACTIVE_DOWNLOADS[dl_id]["action"] in ["paused", "cancelled"]:
                raise ValueError("User Halted")

        record_download_output(dl_id, data.get("filename"))

        if data["status"] == "downloading":
            total_bytes = (
                data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            )
            downloaded = data.get("downloaded_bytes", 0)
            percent = (
                round((downloaded / total_bytes) * 100, 1) if total_bytes > 0 else 0
            )
            raw_speed = data.get("_speed_str", "0 B/s")
            clean_speed = re.sub(
                r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", raw_speed
            ).strip()
            with _downloads_lock:
                ACTIVE_DOWNLOADS[dl_id].update(
                    {
                        "percent": percent,
                        "received": downloaded,
                        "totalBytes": total_bytes,
                        "speed": clean_speed,
                        "state": "in_progress",
                        "tmpfilename": data.get("tmpfilename"),
                    }
                )
        elif data["status"] == "finished":
            record_download_output(dl_id, data.get("filename"))
            with _downloads_lock:
                ACTIVE_DOWNLOADS[dl_id].update(
                    {"percent": 100, "speed": "Finalizing stream chunk..."}
                )
        elif data["status"] == "error":
            with _downloads_lock:
                ACTIVE_DOWNLOADS[dl_id].update(
                    {"state": "error", "completedTime": time.time()}
                )

    def postprocessor_hook(data: dict) -> None:
        if data["status"] == "started":
            with _downloads_lock:
                if data.get("postprocessor") == "Merger":
                    ACTIVE_DOWNLOADS[dl_id].update(
                        {"speed": "Merging Audio & Video..."}
                    )
                else:
                    ACTIVE_DOWNLOADS[dl_id].update({"speed": "Post-processing..."})

    def download_task_resume() -> None:
        fmt = download["req_format_id"] if download["req_format_id"] else "best"
        outtmpl = (
            download["req_filename"]
            or f"YouTube_Video_{download['req_video_id']}.%(ext)s"
        )
        if download["req_filename"]:
            base, _ext = os.path.splitext(download["req_filename"])
            outtmpl = f"{base}.%(ext)s"
        source_url = download.get("req_source_url")
        target_url = (
            source_url
            or f"https://www.youtube.com/watch?v={download['req_video_id']}"
        )
        ydl_opts = {
            **get_ydl_common_opts(pin_android=(fmt == "18" and not source_url)),
            "format": fmt,
            "outtmpl": str(SAVE_PATH / outtmpl),
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "merge_output_format": "mp4",
        }

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:  # type: ignore[arg-type]
                ydl.download([target_url])

            with _downloads_lock:
                should_finalize = ACTIVE_DOWNLOADS.get(dl_id, {}).get("action") not in [
                    "paused",
                    "cancelled",
                ]

            if should_finalize:
                # Resolve the final output path outside the lock to avoid nested lock acquisition.
                final_path = get_download_final_path(
                    dl_id, download["req_filename"], download["req_video_id"]
                )
                final_size = final_path.stat().st_size if final_path.exists() else 0

            with _downloads_lock:
                if ACTIVE_DOWNLOADS.get(dl_id, {}).get("action") not in [
                    "paused",
                    "cancelled",
                ]:
                    ACTIVE_DOWNLOADS[dl_id]["path"] = str(final_path)
                    ACTIVE_DOWNLOADS[dl_id].update(
                        {
                            "percent": 100,
                            "state": "finished",
                            "completedTime": time.time(),
                            "speed": "Done",
                            "totalBytes": final_size,
                            "name": final_path.name,
                        }
                    )
        except ValueError as exc:
            if str(exc) != "User Halted":
                with _downloads_lock:
                    ACTIVE_DOWNLOADS[dl_id].update(
                        {
                            "state": "error",
                            "error": public_download_error(exc),
                            "completedTime": time.time(),
                        }
                    )
        except Exception as exc:
            with _downloads_lock:
                ACTIVE_DOWNLOADS[dl_id].update(
                    {"state": "error", "error": public_download_error(exc), "completedTime": time.time()}
                )
        finally:
            with _downloads_lock:
                if ACTIVE_DOWNLOADS[dl_id].get("action") == "paused":
                    ACTIVE_DOWNLOADS[dl_id].update(
                        {"state": "paused", "speed": "Paused"}
                    )
                elif ACTIVE_DOWNLOADS[dl_id].get("action") == "cancelled":
                    ACTIVE_DOWNLOADS[dl_id].update(
                        {"state": "cancelled", "completedTime": time.time()}
                    )
                    tmp = ACTIVE_DOWNLOADS[dl_id].get("tmpfilename")
                    if tmp and os.path.exists(tmp):
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass

    threading.Thread(target=download_task_resume, daemon=True).start()
    return {"status": "success"}


@app.get("/downloads/{dl_id}/cancel")
async def cancel_download(
    dl_id: str, x_savezone_auth: str | None = Header(default=None)
):
    require_auth(x_savezone_auth)

    with _downloads_lock:
        if dl_id not in ACTIVE_DOWNLOADS:
            raise HTTPException(status_code=400, detail="Not found")

        ACTIVE_DOWNLOADS[dl_id]["action"] = "cancelled"
        if ACTIVE_DOWNLOADS[dl_id]["state"] in ["paused", "error"]:
            ACTIVE_DOWNLOADS[dl_id]["state"] = "cancelled"
            ACTIVE_DOWNLOADS[dl_id]["completedTime"] = time.time()
            tmp = ACTIVE_DOWNLOADS[dl_id].get("tmpfilename")
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return {"status": "success"}


def select_audio_format(info: dict, format_id: str | None, audio_lang: str | None = None) -> tuple[dict | None, list]:
    """Pick the playback format from extracted info.

    Returns (chosen, ordered_formats). YouTube serves DASH itags (m4a and
    webm audio-only) as fragmented streams AND caps them at ~700KB without
    PO tokens — they die mid-playback. Muxed progressive formats (classic
    format 18, only from the android client) stream fully, so they are the
    preferred playback source; the audio-only list is still returned for
    the UI quality switcher.
    """
    all_formats: list = info.get("formats") or []
    audio_formats: list = []
    progressive: list = []
    for fmt in all_formats:
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        entry = {
            "format_id": fmt.get("format_id"),
            "ext": fmt.get("ext"),
            "abr": fmt.get("abr", 0) or fmt.get("tbr", 0),
            "url": fmt.get("url"),
            "language": fmt.get("language"),
            "http_headers": fmt.get("http_headers") or info.get("http_headers") or {},
        }
        # Manifest-only and URL-less entries cannot be proxied as media files.
        if not entry["url"] or fmt.get("protocol") in {"m3u8", "m3u8_native", "http_dash_segments"}:
            continue
        has_audio = acodec not in (None, "none")
        has_video = vcodec not in (None, "none")

        if has_audio and not has_video:
            audio_formats.append(entry)
        elif has_audio and has_video and fmt.get("ext") == "mp4":
            # Muxed progressive (itag 18/22) — full unrestricted access.
            progressive.append(entry)

    audio_formats = sorted(
        audio_formats, key=lambda item: item["abr"], reverse=True
    )
    # Smallest muxed progressive = itag 18 (360p) — least bandwidth.
    progressive = sorted(
        progressive, key=lambda item: item["abr"]
    )

    webm = [f for f in audio_formats if f.get("ext") == "webm"]
    ranked = webm if webm else list(audio_formats)
    ordered_formats = webm + [f for f in audio_formats if f.get("ext") != "webm"]
    chosen = None

    if format_id and format_id != "null":
        chosen = next(
            (fmt for fmt in audio_formats if fmt["format_id"] == format_id),
            None,
        )
        if not chosen:
            if format_id in {"bestaudio", "high", "medium", "low"}:
                # Quality tiers cannot beat the ~700KB cap on DASH URLs —
                # always fall back to the reliable progressive source.
                chosen = None

    if not chosen and audio_lang:
        # Dubbed audio: pick the best playable audio-only track in the
        # requested language. Progressive formats never carry dubs.
        lang_matches = [f for f in ranked if (f.get("language") or "") == audio_lang]
        if lang_matches:
            chosen = lang_matches[0]

    if not chosen:
        chosen = progressive[0] if progressive else (ranked[0] if ranked else None)
    return chosen, ordered_formats


def list_audio_languages(audio_formats: list) -> list:
    """Distinct playable audio languages, best format each, original first."""
    best: dict[str, dict] = {}
    for fmt in audio_formats:
        code = fmt.get("language") or ""
        if code not in best or (fmt.get("abr") or 0) > (best[code].get("abr") or 0):
            best[code] = {
                "code": code or None,
                "format_id": fmt.get("format_id"),
                "abr": round(fmt.get("abr") or 0),
            }
    return sorted(best.values(), key=lambda item: (item["code"] is not None, item["code"] or ""))


def _is_format_selection_error(exc: Exception) -> bool:
    """True when yt-dlp failed while choosing a format, not reading the video."""
    message = str(exc).lower()
    return (
        "requested format is not available" in message
        or "requested format not available" in message
        or "no video formats found" in message
    )


def _first_line(exc: Exception) -> str:
    """One short line of a yt-dlp error, for a log line and an error detail."""
    text = " ".join(str(exc).split())
    return text[:160] or type(exc).__name__


class NoPlayableAudioError(RuntimeError):
    """yt-dlp read the video but nothing in it can be played as audio."""

    def __init__(self, video_id: str, attempts: list, last_error: Exception | None = None,
                 rolled_back: str | None = None, formats: list | None = None,
                 live_status: str | None = None):
        self.video_id = video_id
        self.attempts = attempts
        self.last_error = last_error
        self.rolled_back = rolled_back
        # yt-dlp's own answer to "is this a broadcast?" (is_live, was_live, ...),
        # so the caller never has to guess it from an error message.
        self.live_status = (live_status or "").lower() or None
        # What the last client did list, so the caller can tell "this video has
        # no audio track" apart from "no client would give us anything".
        self.formats = formats or []
        detail = "No audio format found for this video"
        if rolled_back:
            detail = f"{detail}. yt-dlp {rolled_back} restored; restart the engine to use it"
        elif last_error is not None:
            # The video was read but a client still failed: say what yt-dlp said,
            # or the code when the cause has one the extension can act on.
            code = classify_engine_error(last_error)
            detail = code if code else f"{detail}. yt-dlp said: {public_download_error(last_error)}"
        elif attempts:
            detail = f"{detail} ({attempts[-1]})"
        super().__init__(detail)


def _is_client_retryable_error(exc: Exception) -> bool:
    """True when a different YouTube client could still answer for this video.

    A format-selection failure, a bot check or a "not available on this app"
    answer is client-shaped: the next client in the list usually serves the
    same video fine. A video that is gone (unavailable, private, members-only)
    stays gone on every client, so those are not retried.
    """
    if _is_format_selection_error(exc):
        return True
    message = str(exc).lower()
    return any(
        needle in message
        for needle in (
            "sign in to confirm",
            "not a bot",
            "not available on this app",
            "unsupported client",
            "no such client",
            "failed to extract any player response",
            "no formats",
            # YouTube serves a stale player response when the page it built
            # the request from is old, and says so in these words. Another
            # client, or the same client a moment later, usually answers.
            "needs to be reloaded",
            "reload the page",
            "player response is stale",
            # A finished broadcast is an ordinary video, but some clients
            # answer for it with the live-stream refusal. Giving up on the
            # first client is what turned a playable archive into "LIVE_STREAM".
            "live stream recording is not available",
            "this live event",
            "is live",
            "premieres in",
        )
    )


def _has_playable_audio(info: dict | None) -> bool:
    """True when playback could pick a format out of this extraction."""
    if not info:
        return False
    chosen, _ = select_audio_format(info, None)
    return chosen is not None


def _resolved_format_entry(info: dict) -> dict | None:
    """The single stream yt-dlp resolved itself when asked for bestaudio/best.

    Returns None for a manifest (m3u8) answer: a playlist is not a media file
    and cannot be relayed to an <audio> element.
    """
    url = info.get("url")
    if not url:
        return None
    protocol = str(info.get("protocol") or "")
    if protocol.startswith("m3u8") or ".m3u8" in str(url):
        return None
    return {
        "format_id": info.get("format_id") or "bestaudio",
        "ext": info.get("ext") or "m4a",
        "abr": info.get("abr") or info.get("tbr") or 0,
        "url": url,
        "language": info.get("language"),
        "http_headers": info.get("http_headers") or {},
        # select_audio_format classifies by codec: this entry is audio only.
        "acodec": info.get("acodec") or "unknown",
        "vcodec": "none",
    }


# Client sets tried in order when resolving a playback stream, best first.
#
# Measured against YouTube in December 2026, on a normal video, one client at
# a time: visionos 5 audio-only formats, tv_samsung 4 (only with a JavaScript
# runtime), and android, mweb, tv, tv_samsung without the runtime, tv_simply,
# web_embedded, web_safari, ios and android_vr all 0. A chain that starts with
# a client that never returns audio burns the request before it reaches one
# that does, so the client that actually works goes first.
#
# ``web`` alone is not in this list: in yt-dlp 2026.12.6 it raises
# UnboundLocalError (``new_player_ytcfg``) once a JavaScript runtime is
# enabled, which reads as a stream failure rather than as a client that has
# nothing to offer. The default set below still includes it, so a fixed
# release picks it up again without a change here.
PLAYBACK_CLIENT_ATTEMPTS: tuple = (
    ("visionos",),  # the one client that hands over audio-only formats today
    None,  # yt-dlp's own default clients: the full DASH list
    ("tv_samsung", "visionos"),
    ("android", "web"),
    ("ios", "mweb"),
)

# What the last playback attempt did, for the Diagnostics panel. The popup can
# only show what the engine tells it, and "no playable audio" without the
# clients that were tried and yt-dlp's own words is what kept this loop of
# fix-and-discover going.
_last_playback_client: str | None = None
_last_stream_failure: dict | None = None


def _record_playback_client(label: str) -> None:
    global _last_playback_client
    _last_playback_client = label


def record_stream_failure(
    video_id: str, code: str, attempts=None, last_error=None
) -> None:
    """Keep the last failure so Diagnostics can show it without a log hunt."""
    global _last_stream_failure
    _last_stream_failure = {
        "video_id": video_id,
        "code": code,
        "at": time.time(),
        "attempts": list(attempts or []),
        "error": _first_line(last_error) if last_error is not None else None,
    }


_SIGN_IN_HINTS = (
    "sign in",
    "confirm you",
    "not a bot",
    "login required",
    "private video",
    "members-only",
    "age-restricted",
)


def _looks_like_sign_in_required(error) -> bool:
    """True when the last error says cookies are the answer, not their absence."""
    if error is None:
        return False
    text = str(error).lower()
    return any(hint in text for hint in _SIGN_IN_HINTS)


def _extract_info_for_stream(video_id: str) -> dict:
    """Extract the metadata playback picks its format from.

    Playback chooses its own format from ``info["formats"]`` (select_audio_format),
    so yt-dlp must not select one. Each client set in PLAYBACK_CLIENT_ATTEMPTS
    is tried until one returns a video with a playable audio track: an
    extraction that succeeds but yields nothing playable (storyboards only,
    URL-less SABR entries) is a miss, not an answer. When no client produces
    audio, yt-dlp is asked to resolve one stream itself as a last resort, and
    only then does playback fail, with yt-dlp's own reason attached.
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    logger = logging.getLogger("uvicorn.error")
    attempts: list = []
    last_info: dict | None = None
    last_error: Exception | None = None

    # Two credential passes. With the saved session, YouTube stops asking a
    # signed-in user to prove they are not a bot, which is what makes the
    # second and third video of a session fail while the first one plays. The
    # anonymous pass is the counter-case: with account cookies some clients
    # only offer DRM or SABR entries, and the same video plays without them.
    # The anonymous pass is skipped when the failure was a sign-in request,
    # because dropping cookies cannot fix that.
    cookie_passes = [True, False] if session_cookies_present() else [False]
    for pass_index, use_cookies in enumerate(cookie_passes):
        if pass_index and _looks_like_sign_in_required(last_error):
            break
        for clients in PLAYBACK_CLIENT_ATTEMPTS:
            label = "+".join(clients) if clients else "default"
            if not use_cookies:
                label += " (no cookies)"
            opts = get_ydl_common_opts(use_session_cookies=use_cookies)
            opts["format"] = "all"
            if clients:
                opts["extractor_args"] = {"youtube": {"player_client": list(clients)}}
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
                    info = ydl.extract_info(url, download=False)
            except Exception as exc:  # noqa: BLE001 - classified just below
                last_error = exc
                attempts.append(f"{label}: {_first_line(exc)}")
                logger.warning(
                    "Extraction failed for %s with client %s: %s", video_id, label, str(exc)[:200]
                )
                if not _is_client_retryable_error(exc):
                    raise
                continue

            if _has_playable_audio(info):
                _record_playback_client(label)
                return info
            last_info = info or {}
            count = len(last_info.get("formats") or [])
            attempts.append(f"{label}: {count} formats, none playable as audio")
            logger.warning(
                "Client %s returned no playable audio for %s (%s formats)", label, video_id, count
            )

    # Last resort: let yt-dlp resolve a single stream. Some videos expose one
    # URL (HLS, or a SABR-resolved track) that never appears as a playable
    # entry in the format list.
    opts = get_ydl_common_opts()
    opts["format"] = "bestaudio/best"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
            resolved = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - reported with the other attempts
        last_error = exc
        attempts.append(f"bestaudio/best: {_first_line(exc)}")
        resolved = None
    if resolved:
        entry = _resolved_format_entry(resolved)
        if entry:
            info = dict(last_info or resolved)
            info["formats"] = list((last_info or {}).get("formats") or []) + [entry]
            return info

    # Nothing worked. If this engine auto-updated its downloader recently, a
    # bad release is the likeliest cause: put the previous one back and say so.
    rolled_back = engine_updates.note_extraction_failure(video_id)

    if last_info is None and last_error is not None:
        # Nothing was ever extracted: hand yt-dlp's own error to the caller so
        # the answer carries the real reason instead of a generic 400.
        if rolled_back:
            raise RuntimeError(
                f"{last_error} (yt-dlp {rolled_back} restored; restart the engine to use it)"
            )
        raise last_error
    raise NoPlayableAudioError(
        video_id, attempts, last_error, rolled_back,
        formats=(last_info or {}).get("formats") or [],
        live_status=(last_info or {}).get("live_status"),
    )


# /stream answers a code, and "no playable audio" covers three different
# problems with three different fixes. The engine can tell two of them apart.
STREAM_NO_AUDIO_DOWNLOADER = "STREAM_NO_AUDIO_DOWNLOADER"
STREAM_NO_AUDIO_TRACK = "STREAM_NO_AUDIO_TRACK"

_STORYBOARD_EXTS = frozenset({"mhtml", "jpg", "jpeg", "png", "webp", "gif"})


def _is_real_media_format(fmt) -> bool:
    """True for a format that is media, not a storyboard or a manifest stub."""
    if not isinstance(fmt, dict):
        return False
    if str(fmt.get("ext") or "").lower() in _STORYBOARD_EXTS:
        return False
    return bool(fmt.get("url") or fmt.get("fragments"))


def _says_no_audio_at_all(formats) -> bool:
    """True when every real format says it carries no audio codec.

    Only a format that states ``acodec: none`` counts. An unknown codec is not
    evidence either way, so it never turns into "this video has no audio".
    """
    real = [fmt for fmt in formats or [] if _is_real_media_format(fmt)]
    if not real:
        return False
    return all(str(fmt.get("acodec") or "").lower() == "none" for fmt in real)


def downloader_behind() -> str | None:
    """Why the running engine's downloader may be the cause, or None.

    A newer yt-dlp that is installed but not running is the first thing to
    rule out when YouTube stops handing over playable formats: the running
    process keeps the copy it imported at start.
    """
    try:
        state = engine_updates.state_summary()
    except Exception:  # noqa: BLE001 - advice only, never a failure here
        state = {}
    if state.get("pending_restart"):
        return "a newer downloader is installed and the engine has not restarted"
    age = ytdlp_age_days(getattr(yt_dlp.version, "__version__", ""))
    if age is not None and age > YTDLP_STALE_AFTER_DAYS:
        return f"the downloader in the running engine is {age} days old"
    return None


def stream_no_audio_code(
    *, formats=None, last_error=None, rolled_back=None, live_status=None
) -> str:
    """Which "no playable audio" this is, as a code the page can act on.

    Order matters: a reason yt-dlp gave that the page already has words for
    wins (sign-in, rate limit, stale page); then direct evidence about the
    video; then the downloader; then the honest "we do not know".
    """
    if rolled_back:
        return STREAM_NO_AUDIO_DOWNLOADER
    status = (live_status or "").lower()
    if status in LIVE_STATUSES:
        # yt-dlp said what this video is, and it is a broadcast right now.
        return LIVE_STREAM
    if last_error is not None:
        known = classify_engine_error(str(last_error))
        if known == LIVE_STREAM and status:
            # yt-dlp said "live" but also said what the video is, and it is not
            # a broadcast: a finished archive must not be refused as one.
            known = None
        if known and re.fullmatch(r"[A-Z][A-Z_]+", str(known)):
            return known
    if _says_no_audio_at_all(formats):
        return STREAM_NO_AUDIO_TRACK
    if downloader_behind():
        return STREAM_NO_AUDIO_DOWNLOADER
    return STREAM_NO_AUDIO


def log_stream_failure(video_id: str, code: str, attempts=None, last_error=None) -> None:
    """One line he can copy: the code, what each client said, and yt-dlp's own words.

    The engine's stdout/stderr is engine.log on Windows, so this is the line to
    ask for when the card is not enough.
    """
    tried = "; ".join(str(item)[:120] for item in (attempts or [])[-4:]) or "none"
    detail = str(last_error)[:300] if last_error is not None else "no error"
    logging.getLogger("uvicorn.error").warning(
        "%s for %s | clients: %s | yt-dlp: %s", code, video_id, tried, detail
    )
    # Keep the same line for the Diagnostics panel, so the popup can show what
    # the engine actually tried without asking him to open engine.log.
    record_stream_failure(video_id, code, attempts, last_error)


def resolve_stream_url(video_id: str, format_id: str | None) -> dict:
    """Resolve (with cache) the googlevideo URL for playback.

    Returns {"url", "ext", "format_id", "expires"}.
    """
    cache_key = f"{video_id}:{format_id or 'default'}"
    now = time.time()
    with _stream_url_cache_lock:
        cached = _stream_url_cache.get(cache_key)
        if cached and cached["expires"] > now:
            return cached

    try:
        info = _extract_info_for_stream(video_id)
    except NoPlayableAudioError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    chosen, _ = select_audio_format(info, format_id)
    if not chosen:
        raise HTTPException(
            status_code=400, detail="No audio format found for this video"
        )
    entry = {
        "url": chosen["url"],
        "http_headers": chosen.get("http_headers", {}),
        "ext": chosen["ext"],
        "format_id": chosen["format_id"],
        "expires": now + STREAM_URL_TTL_SECONDS,
    }
    with _stream_url_cache_lock:
        _stream_url_cache[cache_key] = entry
        _prune_expired(_stream_url_cache, now, 0, "expires", STREAM_CACHE_MAX_ENTRIES)
    return entry


def _relay_upstream(upstream, chunk_size: int = 65536):
    """Relay the CDN response to the browser and close it when the browser stops.

    Starlette closes this generator when the client disconnects (tab closed,
    element destroyed, seek, page reload), so the engine stops pulling from the
    CDN as soon as nothing is listening; the stream is request-scoped and is
    never left running behind a new player.
    """
    try:
        while True:
            chunk = upstream.read(chunk_size)
            if not chunk:
                break
            yield chunk
    finally:
        upstream.close()


def drop_stream_cache(video_id: str) -> int:
    """Forget every cached stream URL for one video. Returns how many went.

    The refresh button calls this, so a resolve that failed, or one that aged
    past YouTube's window, cannot answer for the video in front of him now.
    """
    prefix = f"{video_id}:"
    with _stream_url_cache_lock:
        keys = [key for key in _stream_url_cache if key.startswith(prefix)]
        for key in keys:
            _stream_url_cache.pop(key, None)
    return len(keys)


@app.get("/stream/{video_id}")
def get_stream(
    request: Request,
    video_id: str,
    format_id: str | None = None,
    audio_lang: str | None = None,
    refresh: int = 0,
    x_savezone_auth: str | None = Header(default=None),
):
    require_auth(x_savezone_auth)
    refuse_during_install()
    try:
        video_id = sanitize_video_id(video_id)
    except HTTPException:
        # A code, not a sentence: the page logs and renders codes, and a
        # sentence here is what used to arrive as "(no code)".
        raise HTTPException(status_code=400, detail=INVALID_VIDEO_ID)

    if refresh:
        # The refresh button asks for a fresh answer, not a cached one.
        drop_stream_cache(video_id)

    try:
        try:
            info = _extract_info_for_stream(video_id)
            remember_formats(video_id, collect_and_dedupe_formats(info))
        except NoPlayableAudioError as exc:
            # Which of the three problems this is, and the line to ask him for.
            code = stream_no_audio_code(
                formats=exc.formats, last_error=exc.last_error,
                rolled_back=exc.rolled_back, live_status=exc.live_status,
            )
            log_stream_failure(video_id, code, exc.attempts, exc.last_error)
            raise HTTPException(status_code=400, detail=code) from exc
        chosen, ordered_formats = select_audio_format(info, format_id, audio_lang)
        if not chosen:
            code = stream_no_audio_code(formats=info.get("formats"))
            log_stream_failure(video_id, code)
            raise HTTPException(status_code=400, detail=code)

        entry = {
            "url": chosen["url"],
            "http_headers": chosen.get("http_headers", {}),
            "ext": chosen["ext"],
            "format_id": chosen["format_id"],
            "expires": time.time() + STREAM_URL_TTL_SECONDS,
        }
        with _stream_url_cache_lock:
            # Cache under both the requested key and the resolved format id,
            # so the follow-up /audio call (play_url pins the format) hits.
            _stream_url_cache[f"{video_id}:{format_id or 'default'}"] = entry
            _stream_url_cache[f"{video_id}:{chosen['format_id']}"] = entry
            _prune_expired(_stream_url_cache, time.time(), 0, "expires", STREAM_CACHE_MAX_ENTRIES)

        audio_params = {"t": API_AUTH_TOKEN}
        if chosen["format_id"]:
            audio_params["format_id"] = chosen["format_id"]
        audio_path = f"/audio/{video_id}?{urlencode(audio_params)}"

        return {
            "url": chosen["url"],
            # Browsers (esp. Brave) block direct googlevideo requests from
            # non-player contexts, so playback must go through localhost.
            "play_url": f"{str(request.base_url).rstrip('/')}{audio_path}",
            "title": info.get("title", "YouTube Audio"),
            "artist": info.get("uploader", "YouTube"),
            "duration": info.get("duration", 0),
            "bitrate": chosen["abr"],
            "formats": [{k: v for k, v in fmt.items() if k != "http_headers"} for fmt in ordered_formats],
            "current_format_id": chosen["format_id"],
            "audio_languages": list_audio_languages(ordered_formats),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Stream extraction failed for %s: %s", video_id, exc)
        reason = str(public_download_error(exc) or "")
        if not re.fullmatch(r"[A-Z][A-Z_]+", reason):
            # Keep the sentence (the page's retry and its wording both read
            # it) but put a code in front, so the failure is never "(no code)".
            reason = f"{STREAM_FAILED}: {reason}" if reason else STREAM_FAILED
        raise HTTPException(status_code=400, detail=reason)


def require_media_auth(request: Request, x_savezone_auth: str | None) -> None:
    """Auth for media endpoints.

    <audio> elements cannot send custom headers, so the token is also
    accepted as a ?t= query parameter (embedded in play_url).
    """
    if x_savezone_auth == API_AUTH_TOKEN:
        return
    if request.query_params.get("t") == API_AUTH_TOKEN:
        return
    raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/audio/{video_id}")
def proxy_audio(
    request: Request,
    video_id: str,
    format_id: str | None = None,
    x_savezone_auth: str | None = Header(default=None),
):
    """Stream audio to the browser through the engine.

    The <audio> element cannot fetch googlevideo directly (Brave blocks it),
    so we pipe from localhost instead. The resolved URL is a progressive
    (format 18) file with unrestricted access; the client's Range header is
    forwarded so seeking keeps working when the CDN honors it.
    """
    require_media_auth(request, x_savezone_auth)
    refuse_during_install()
    video_id = sanitize_video_id(video_id)

    resolved = resolve_stream_url(video_id, format_id)

    upstream_headers = {"User-Agent": "Mozilla/5.0", **resolved.get("http_headers", {})}
    # Do not forward a browser Origin or the local engine auth token to a CDN.
    upstream_headers = {key: value for key, value in upstream_headers.items()
                        if key.lower() not in {"origin", "host", "x-savezone-auth", "range"}}
    client_range = request.headers.get("range")
    if client_range:
        upstream_headers["Range"] = client_range

    try:
        upstream = urllib.request.urlopen(
            urllib.request.Request(resolved["url"], headers=upstream_headers),
            timeout=15,
        )
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Media upstream failed for %s: %s", video_id, type(exc).__name__ + ": " + str(exc))
        raise HTTPException(status_code=502, detail=f"Upstream fetch failed: {exc}")

    default_ct = "audio/webm" if resolved["ext"] == "webm" else "audio/mp4"
    content_type = upstream.headers.get("Content-Type", default_ct) or default_ct

    resp_headers = {"Cache-Control": "no-store", "Accept-Ranges": "bytes"}
    for header in ("Content-Range", "Content-Length"):
        value = upstream.headers.get(header)
        if value:
            resp_headers[header] = value

    return StreamingResponse(
        _relay_upstream(upstream),
        status_code=206 if upstream.status == 206 else 200,
        media_type=content_type,
        headers=resp_headers,
    )


ENGINE_PORT = 18743


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.4)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _engine_already_there(port: int) -> bool:
    """True when the program holding the port is this engine, not a stranger."""
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/ping", timeout=2
        ) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        return payload.get("engine") == "savezone"
    except Exception:
        return False


if __name__ == "__main__":
    if _port_in_use(ENGINE_PORT):
        if _engine_already_there(ENGINE_PORT):
            print(
                f"SaveZone engine is already running on port {ENGINE_PORT}. "
                "Nothing to start."
            )
            raise SystemExit(0)
        print(
            f"Port {ENGINE_PORT} is held by another program, so SaveZone cannot "
            "start. Close that program (or restart Windows) and run SaveZone again."
        )
        raise SystemExit(1)
    print(f"Starting yt-dlp local extractor API on http://127.0.0.1:{ENGINE_PORT}")
    print("Engine strictly silences HTTP access logs for clean terminal output.")
    uvicorn.run(app, host="127.0.0.1", port=ENGINE_PORT, access_log=False)
