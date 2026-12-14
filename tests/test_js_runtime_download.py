"""The JavaScript runtime download: disclosed, pinned, and refusable.

The engine fetches one known Deno build for YouTube's challenge scripts. It has
to say what it is doing and where from, refuse an archive that does not match
its published checksum, and stop entirely when the user says no.
"""
import hashlib
import json

import pytest

import js_runtime


@pytest.fixture(autouse=True)
def sandbox(monkeypatch, tmp_path):
    monkeypatch.setattr(js_runtime, "_state_dir", lambda: tmp_path / "state")
    monkeypatch.setattr(js_runtime, "find_runtime", lambda refresh=False: None)
    monkeypatch.delenv("SAVEZONE_NO_JS_RUNTIME_DOWNLOAD", raising=False)
    monkeypatch.setattr(js_runtime, "_download_state", {"state": "idle", "detail": None, "at": None})
    return tmp_path


def _asset():
    return js_runtime.DENO_ASSETS[(js_runtime.platform.system(), js_runtime.platform.machine())]


def _deno_zip() -> bytes:
    """A stand-in for the release archive: a zip with the binary inside."""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(js_runtime._exe("deno"), b"binary")
    return buffer.getvalue()


def test_the_download_says_what_where_and_how_big(sandbox, monkeypatch):
    """The log names the version, the URL, the size and the pin before fetching."""
    payload = _deno_zip()
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(js_runtime.DENO_SHA256, _asset(), digest)
    seen = []
    fetched = {"done": False}

    def fake_fetch(url):
        seen.append(url)
        fetched["done"] = True
        return payload

    monkeypatch.setattr(js_runtime, "_fetch", fake_fetch)
    monkeypatch.setattr(js_runtime, "probe", lambda path: f"deno {js_runtime.DENO_VERSION}")
    monkeypatch.setattr(
        js_runtime, "find_runtime",
        lambda refresh=False: (
            {"name": "deno", "path": "/deno", "version": f"deno {js_runtime.DENO_VERSION}"}
            if fetched["done"] else None
        ),
    )

    js_runtime.ensure_runtime(log=lambda line: seen.append(("log", line)))

    lines = [item[1] for item in seen if isinstance(item, tuple)]
    assert lines, "it says what it is about to do"
    said = " ".join(lines)
    assert js_runtime.DENO_VERSION in said
    assert "github.com/denoland/deno" in said
    assert "challenge scripts" in said, "it says what the runtime is for"
    assert "MB" in said, "it says how big it is"
    assert "checksum" in said, "it says the archive is pinned"
    assert "SAVEZONE_NO_JS_RUNTIME_DOWNLOAD" in said, "it says how to refuse"
    assert js_runtime.download_state()["state"] == "done"


def test_an_archive_that_does_not_match_the_pin_is_refused(sandbox, monkeypatch):
    monkeypatch.setattr(js_runtime, "_fetch", lambda url: b"not the archive we pinned")
    monkeypatch.setitem(js_runtime.DENO_SHA256, _asset(), "0" * 64)

    assert js_runtime.ensure_runtime() is None

    state = js_runtime.download_state()
    assert state["state"] == "failed"
    assert "checksum" in state["detail"]
    assert not (sandbox / "state" / "js-runtime" / "deno").exists(), "nothing was written"


def test_the_download_can_be_refused(sandbox, monkeypatch):
    monkeypatch.setenv("SAVEZONE_NO_JS_RUNTIME_DOWNLOAD", "1")
    called = []
    monkeypatch.setattr(js_runtime, "_fetch", lambda url: called.append(url) or b"")

    assert js_runtime.ensure_runtime() is None

    assert called == [], "nothing is fetched when the user said no"
    assert js_runtime.download_state()["state"] == "disabled"
    assert js_runtime.download_enabled() is False


def test_the_settings_file_can_refuse_it_too(sandbox, monkeypatch):
    import platform_paths

    monkeypatch.setattr(platform_paths, "settings_dir", lambda: sandbox / "cfg")
    (sandbox / "cfg").mkdir()
    (sandbox / "cfg" / "settings.json").write_text(
        json.dumps({"js_runtime_download": False}), encoding="utf-8"
    )
    called = []
    monkeypatch.setattr(js_runtime, "_fetch", lambda url: called.append(url) or b"")

    assert js_runtime.download_enabled() is False
    assert js_runtime.ensure_runtime() is None
    assert called == []


def test_the_pin_is_a_version_not_latest(sandbox):
    assert "{version}" in js_runtime.DENO_DOWNLOAD_URL, "the URL takes a pinned version"
    assert "latest" not in js_runtime.DENO_DOWNLOAD_URL
    assert js_runtime.DENO_VERSION
    for asset in set(js_runtime.DENO_ASSETS.values()):
        assert asset in js_runtime.DENO_SHA256, f"{asset} has no pinned checksum"
        assert len(js_runtime.DENO_SHA256[asset]) == 64
