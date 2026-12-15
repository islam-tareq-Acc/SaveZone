"""The playback path that made YouTube fail for a normal Windows install.

Two things are established by evidence, not by memory:

* yt-dlp needs an external JavaScript runtime plus the yt-dlp-ejs challenge
  scripts to produce YouTube's signed stream URLs, and it needs a signed-in
  session before YouTube stops answering "Sign in to confirm you're not a bot"
  (https://github.com/yt-dlp/yt-dlp/wiki/ejs, and the PO Token guide).
* Measured against YouTube in December 2026, one client at a time, on a normal
  video: visionos returned 5 audio-only formats, tv_samsung 4 once a runtime
  was enabled, and android, mweb, tv, web_embedded, web_safari, ios and
  android_vr returned 0. A chain that starts with a client that never returns
  audio spends the request before reaching the one that does.

These tests pin the behaviour that came out of that: the working client first,
a credential pass in both directions, a refresh that drops cached URLs, and a
diagnostics answer the popup can show without a log hunt.
"""

import pytest
from fastapi.testclient import TestClient

import js_runtime
import server

AUTH = {"X-SaveZone-Auth": server.API_AUTH_TOKEN}


def _audio_only(fmt_id="251"):
    return {
        "format_id": fmt_id,
        "ext": "webm",
        "acodec": "opus",
        "vcodec": "none",
        "url": "https://example.invalid/audio",
        "abr": 128,
    }


def _muxed(fmt_id="18"):
    return {
        "format_id": fmt_id,
        "ext": "mp4",
        "acodec": "mp4a",
        "vcodec": "avc1",
        "url": "https://example.invalid/muxed",
    }


class FakeYDL:
    """Records the options each attempt used and answers with a scripted list."""

    def __init__(self, opts):
        self.opts = opts
        FakeYDL.calls.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):  # noqa: ARG002
        index = len(FakeYDL.calls) - 1
        answer = FakeYDL.answers[min(index, len(FakeYDL.answers) - 1)]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def fake_ydl(monkeypatch):
    FakeYDL.calls = []
    FakeYDL.answers = [{"formats": [_audio_only()], "title": "t"}]
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", FakeYDL)
    return FakeYDL


def test_visionos_is_tried_first():
    """The only client that hands over audio-only formats goes first."""
    assert server.PLAYBACK_CLIENT_ATTEMPTS[0] == ("visionos",)


def test_no_process_wide_preferred_client_survives():
    """One video's winning client used to steer every later video and tab."""
    assert not hasattr(server, "_preferred_youtube_client")


def test_web_is_not_pinned_alone():
    """`web` alone raises UnboundLocalError in yt-dlp 2026.12.6."""
    for attempt in server.PLAYBACK_CLIENT_ATTEMPTS:
        assert attempt != ("web",)


def test_first_attempt_that_has_audio_wins(monkeypatch, fake_ydl):
    monkeypatch.setattr(server, "session_cookies_present", lambda: False)
    info = server._extract_info_for_stream("dQw4w9WgXcQ")
    assert info["formats"]
    assert len(fake_ydl.calls) == 1, "a working client must end the search"
    assert fake_ydl.calls[0]["extractor_args"]["youtube"]["player_client"] == ["visionos"]


def test_session_cookies_are_used_first(monkeypatch, fake_ydl):
    monkeypatch.setattr(server, "session_cookies_present", lambda: True)
    server._extract_info_for_stream("dQw4w9WgXcQ")
    assert "cookiefile" in fake_ydl.calls[0], "a saved session must be tried first"


def test_no_audio_with_cookies_falls_back_to_anonymous(monkeypatch, fake_ydl):
    """Authenticated sessions get SABR/DRM on some clients; anonymous does not."""
    monkeypatch.setattr(server, "session_cookies_present", lambda: True)
    # Every client in the cookie pass answers with formats that carry no audio,
    # then the anonymous pass finds one.
    no_audio = {"formats": [{"format_id": "sb0", "acodec": "none", "vcodec": "none"}]}
    count = len(server.PLAYBACK_CLIENT_ATTEMPTS)
    fake_ydl.answers = [no_audio] * count + [{"formats": [_audio_only()]}]

    info = server._extract_info_for_stream("dQw4w9WgXcQ")

    assert info["formats"]
    assert len(fake_ydl.calls) == count + 1
    assert "cookiefile" in fake_ydl.calls[0]
    assert "cookiefile" not in fake_ydl.calls[-1], "the fallback pass must be anonymous"


def test_sign_in_error_skips_the_anonymous_pass(monkeypatch, fake_ydl):
    """Dropping cookies cannot fix "confirm you're not a bot"."""
    monkeypatch.setattr(server, "session_cookies_present", lambda: True)
    sign_in = server.yt_dlp.utils.ExtractorError(
        "Sign in to confirm you're not a bot", expected=False
    )
    fake_ydl.answers = [sign_in]

    with pytest.raises(Exception):
        server._extract_info_for_stream("dQw4w9WgXcQ")

    # Every call still carried the session: the anonymous pass never started
    # (the extra call at the end is the single-stream last resort).
    assert all("cookiefile" in opts for opts in fake_ydl.calls)
    assert len(fake_ydl.calls) == len(server.PLAYBACK_CLIENT_ATTEMPTS) + 1


def test_drop_stream_cache_only_touches_one_video():
    with server._stream_url_cache_lock:
        server._stream_url_cache.clear()
        server._stream_url_cache["AAA:default"] = {"expires": 1}
        server._stream_url_cache["AAA:251"] = {"expires": 1}
        server._stream_url_cache["BBB:default"] = {"expires": 1}

    assert server.drop_stream_cache("AAA") == 2
    assert "BBB:default" in server._stream_url_cache


def test_refresh_param_drops_the_cached_url(monkeypatch):
    video_id = "CCCCCCCCCCC"
    with server._stream_url_cache_lock:
        server._stream_url_cache[f"{video_id}:default"] = {
            "url": "https://stale.invalid", "ext": "webm", "format_id": "251", "expires": 9e12,
        }
    monkeypatch.setattr(
        server, "_extract_info_for_stream", lambda video_id: {"formats": [_audio_only()]}
    )
    client = TestClient(server.app)
    res = client.get(f"/stream/{video_id}", params={"refresh": 1}, headers=AUTH)
    assert res.status_code == 200
    assert res.json()["url"] != "https://stale.invalid"
    with server._stream_url_cache_lock:
        assert server._stream_url_cache[f"{video_id}:default"]["url"] != "https://stale.invalid"


def test_diagnostics_names_the_runtime_clients_and_last_failure(monkeypatch):
    monkeypatch.setattr(server.js_runtime, "describe", lambda: {
        "found": True, "name": "deno", "path": "/x/deno", "version": "deno 2.4.0",
        "ejs": "0.9.0", "download": {"state": "done", "detail": None, "at": 1},
        "minimum": {"deno": "2.3.0"},
    })
    server.record_stream_failure(
        "dQw4w9WgXcQ", server.STREAM_NO_AUDIO,
        ["visionos: 0 formats, none playable as audio"], RuntimeError("yt-dlp said no"),
    )
    client = TestClient(server.app)
    body = client.get("/diagnostics", headers=AUTH).json()

    assert body["javascript"]["name"] == "deno"
    assert body["clients"]["playback_attempts"][0] == "visionos"
    assert body["last_stream_failure"]["video_id"] == "dQw4w9WgXcQ"
    assert body["last_stream_failure"]["code"] == server.STREAM_NO_AUDIO
    assert "visionos" in body["last_stream_failure"]["attempts"][0]
    assert "ytdlp" in body and "cookies" in body


def test_js_runtime_opts_are_empty_without_a_runtime(monkeypatch):
    monkeypatch.setattr(js_runtime, "find_runtime", lambda refresh=False: None)
    assert js_runtime.js_runtimes_opts() == {}


def test_js_runtime_opts_point_at_the_binary(monkeypatch):
    monkeypatch.setattr(js_runtime, "find_runtime", lambda refresh=False: {
        "name": "deno", "path": "/opt/deno", "version": "deno 2.4.0",
    })
    assert js_runtime.js_runtimes_opts() == {"deno": {"path": "/opt/deno"}}


def test_runtime_version_gate_matches_yt_dlp_minimums():
    assert js_runtime._acceptable("deno", "deno 2.3.0") is True
    assert js_runtime._acceptable("deno", "deno 2.2.9") is False
    assert js_runtime._acceptable("node", "v22.0.0") is True
    assert js_runtime._acceptable("node", "v20.11.1") is False
    assert js_runtime._acceptable("deno", None) is False


def test_missing_ejs_asks_yt_dlp_to_fetch_the_scripts(monkeypatch):
    monkeypatch.setattr(js_runtime, "ejs_version", lambda: None)
    assert js_runtime.remote_components_opts() == ["ejs:github"]
    monkeypatch.setattr(js_runtime, "ejs_version", lambda: "0.9.0")
    assert js_runtime.remote_components_opts() == []


def test_refusing_the_challenge_scripts_also_stops_the_github_fetch(monkeypatch, tmp_path):
    """The refusal has to cover yt-dlp's own fetch, not only the pip install.

    yt-dlp can fetch yt-dlp-ejs from GitHub by itself when the package is
    missing, so an opt-out that skipped only the install still left a request
    the user had said no to. With the switch set, the engine must not hand
    yt-dlp a remote_components value at all.
    """
    monkeypatch.setattr(js_runtime, "ejs_version", lambda: None)
    monkeypatch.delenv("SAVEZONE_NO_CHALLENGE_SCRIPTS", raising=False)
    monkeypatch.setattr(server.engine_updates, "settings_dir", lambda: tmp_path)

    # Nothing refused: the fetch is how a plain install still plays.
    assert server.get_ydl_common_opts()["remote_components"] == ["ejs:github"]

    # Refused in the environment.
    monkeypatch.setenv("SAVEZONE_NO_CHALLENGE_SCRIPTS", "1")
    assert "remote_components" not in server.get_ydl_common_opts()

    # Refused in settings.json, the other documented form.
    monkeypatch.delenv("SAVEZONE_NO_CHALLENGE_SCRIPTS")
    (tmp_path / "settings.json").write_text(
        '{"challenge_scripts_download": false}', encoding="utf-8"
    )
    assert "remote_components" not in server.get_ydl_common_opts()

    # The scripts being installed locally still means there is nothing to fetch.
    monkeypatch.setattr(js_runtime, "ejs_version", lambda: "0.9.0")
    assert "remote_components" not in server.get_ydl_common_opts()


# ── the JavaScript runtime path on a fresh Windows install ───────────────────

def test_the_runtime_logger_is_a_one_argument_callable(monkeypatch):
    """engine_updates.log_event takes (kind, message).

    It used to be passed straight in as the runtime's logger, which raised
    TypeError inside the download thread, so a fresh install never fetched a
    runtime and the panel said "none found" with no explanation.
    """
    import inspect

    captured = {}

    def fake_background(log=None):
        captured["log"] = log
        log("fetching a JavaScript runtime for YouTube: test")
        return None

    monkeypatch.setattr(server.js_runtime, "ensure_runtime_in_background", fake_background)
    monkeypatch.setattr(server.engine_updates, "log_event", lambda kind, message: captured.setdefault("events", []).append((kind, message)))
    monkeypatch.setattr(server.js_runtime, "ejs_version", lambda: "0.9.0")

    from fastapi.testclient import TestClient as _TC
    with _TC(server.app):
        pass

    assert callable(captured["log"])
    assert len(inspect.signature(captured["log"]).parameters) == 1
    assert any(kind == "js-runtime" for kind, _ in captured["events"]), captured["events"]


def test_missing_challenge_scripts_are_requested_at_startup(monkeypatch):
    called = {}
    monkeypatch.setattr(server.js_runtime, "ensure_runtime_in_background", lambda log=None: None)
    monkeypatch.setattr(server.js_runtime, "ejs_version", lambda: None)
    # The suite disables this thread for real runs; here we test what a real
    # launch does, so step outside that.
    monkeypatch.setattr(server, "running_under_pytest", lambda: False)
    monkeypatch.setattr(server.engine_updates, "ensure_challenge_scripts", lambda *a, **k: called.setdefault("yes", True))

    from fastapi.testclient import TestClient as _TC
    with _TC(server.app):
        pass
    # The thread may not have run yet; what matters is that it was started.
    import time as _t
    for _ in range(20):
        if called.get("yes"):
            break
        _t.sleep(0.05)
    assert called.get("yes") is True


def test_the_challenge_scripts_are_installed_on_their_own(monkeypatch):
    """yt-dlp-ejs is pure Python and dependency free, so it goes in alone.

    The ``[default]`` extra also pulls brotli, requests, pycryptodomex and
    websockets; a wheel that does not match the user's Python then fails the
    whole install, which is how a challenge-script fix turned into a rollback.
    """
    seen = {}

    class Result:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(command, **kwargs):
        seen["command"] = command
        return Result()

    import types as _types
    monkeypatch.setattr(server.engine_updates, "subprocess", _types.SimpleNamespace(
        run=fake_run, SubprocessError=Exception, CompletedProcess=object))
    assert server.engine_updates.ensure_challenge_scripts() is True
    assert "yt-dlp-ejs" in seen["command"]
    assert "--no-deps" in seen["command"]
    assert not any("yt-dlp[default]" in part for part in seen["command"])


def test_a_failed_runtime_download_is_reported_not_raised(monkeypatch):
    monkeypatch.setattr(js_runtime, "find_runtime", lambda refresh=False: None)
    monkeypatch.setattr(js_runtime, "_fetch", lambda url: (_ for _ in ()).throw(OSError("no network")))
    messages = []
    assert js_runtime.ensure_runtime(log=messages.append) is None
    assert js_runtime.download_state()["state"] == "failed"
    assert any("no network" in m for m in messages)
