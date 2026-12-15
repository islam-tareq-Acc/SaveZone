"""The challenge-scripts refusal must also stop the GitHub fetch.

yt-dlp can fetch the challenge scripts itself when the local package is
missing. That is the same download the switch refuses, so the switch has to
turn off both paths.
"""
import server


def test_refused_scripts_do_not_set_remote_components(monkeypatch):
    monkeypatch.setattr(server.js_runtime, "js_runtimes_opts", lambda: {})
    monkeypatch.setattr(server.js_runtime, "remote_components_opts", lambda: ["ejs:github"])
    monkeypatch.setattr(server.engine_updates, "challenge_scripts_enabled", lambda: False)
    assert "remote_components" not in server.get_ydl_common_opts()


def test_allowed_scripts_keep_remote_components(monkeypatch):
    monkeypatch.setattr(server.js_runtime, "js_runtimes_opts", lambda: {})
    monkeypatch.setattr(server.js_runtime, "remote_components_opts", lambda: ["ejs:github"])
    monkeypatch.setattr(server.engine_updates, "challenge_scripts_enabled", lambda: True)
    assert server.get_ydl_common_opts()["remote_components"] == ["ejs:github"]
