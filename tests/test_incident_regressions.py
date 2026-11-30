"""Regressions for the reported Windows/audio incident. No YouTube access."""
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import threading
import time
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest
import server
import windows_supervisor as supervisor


@pytest.mark.parametrize('code,expected', [(0, False), (10061, True), (111, True), (61, True), (10035, None), (10060, None), (13, None)])
def test_port_probe_preserves_inconclusive_errors(monkeypatch, code, expected):
    sock = MagicMock()
    sock.__enter__.return_value = sock
    sock.connect_ex.return_value = code
    monkeypatch.setattr(supervisor.socket, 'socket', lambda *a: sock)
    assert supervisor.port_is_free(18743) is expected


def fake_info():
    return {'title': 'Test tone', 'formats': [{'format_id': '18', 'ext': 'mp4',
        'url': 'https://media.invalid/test', 'acodec': 'aac', 'vcodec': 'h264',
        'http_headers': {'User-Agent': 'Extractor-Agent', 'Referer': 'https://www.youtube.com/'}}]}


def test_slow_extraction_does_not_block_health(monkeypatch):
    started = threading.Event()
    class Extractor:
        def __init__(self, *args): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def extract_info(self, *a, **kw):
            started.set()
            time.sleep(1.5)
            return fake_info()
    monkeypatch.setattr(server.yt_dlp, 'YoutubeDL', Extractor)
    with TestClient(server.app) as client, ThreadPoolExecutor() as pool:
        future = pool.submit(client.get, '/stream/abcdefghijk', headers={'X-SaveZone-Auth': server.API_AUTH_TOKEN})
        assert started.wait(5)
        before = time.monotonic()
        response = client.get('/ping')
        elapsed = time.monotonic() - before
        assert response.status_code == 200
        assert elapsed < 0.75, f'Health was blocked by extraction for {elapsed:.2f}s'
        assert future.result().status_code == 200


def test_stream_cache_preserves_extractor_headers(monkeypatch):
    class Extractor:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, *a, **kw): return fake_info()
    monkeypatch.setattr(server.yt_dlp, 'YoutubeDL', Extractor)
    server._stream_url_cache.clear()
    with TestClient(server.app) as client:
        response = client.get('/stream/abcdefghijk', headers={'X-SaveZone-Auth': server.API_AUTH_TOKEN})
        assert response.status_code == 200
    assert server._stream_url_cache['abcdefghijk:18']['http_headers']['User-Agent'] == 'Extractor-Agent'


def test_media_proxy_forwards_extractor_headers_and_range(monkeypatch):
    monkeypatch.setattr(server, 'resolve_stream_url', lambda *a: {
        'url': 'https://media.invalid/test', 'ext': 'mp4',
        'http_headers': {'User-Agent': 'Extractor-Agent', 'Referer': 'https://www.youtube.com/'}})
    upstream = MagicMock()
    upstream.status = 206
    upstream.headers = {'Content-Type': 'audio/mp4', 'Content-Range': 'bytes 0-2/3', 'Content-Length': '3'}
    upstream.read.side_effect = [b'abc', b'']
    captured = []
    def open_request(request, **kw):
        captured.append(request)
        return upstream
    monkeypatch.setattr(server.urllib.request, 'urlopen', open_request)
    with TestClient(server.app) as client:
        response = client.get('/audio/abcdefghijk?t=' + server.API_AUTH_TOKEN, headers={'Range': 'bytes=0-2'})
    assert response.status_code == 206
    assert response.content == b'abc'
    assert captured[0].get_header('User-agent') == 'Extractor-Agent'
    assert captured[0].get_header('Range') == 'bytes=0-2'
    assert captured[0].get_header('Referer') == 'https://www.youtube.com/'
    upstream.close.assert_called_once()


def test_inconclusive_probe_allows_real_server_bind(tmp_path, monkeypatch):
    """A timeout is not a reason to refuse starting the user's engine."""
    monkeypatch.setattr(supervisor, 'port_is_free', lambda _port: None)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with ThreadPoolExecutor() as pool:
        future = pool.submit(supervisor.run, tmp_path, port)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if supervisor.health(port):
                    break
                time.sleep(0.1)
            else:
                raise AssertionError('An inconclusive probe prevented server startup')
            state = supervisor.read_json(tmp_path / 'runtime.json')
            assert state.get('engine_pid')
        finally:
            state = supervisor.read_json(tmp_path / 'runtime.json')
            if state.get('instance'):
                supervisor.write_json(tmp_path / 'stop.json', {'instance': state['instance']})
        assert future.result(timeout=25) == 0


def test_url_less_and_manifest_formats_are_not_chosen():
    info = {'formats': [
        {'format_id': 'bad', 'acodec': 'opus', 'vcodec': 'none', 'ext': 'webm', 'url': None},
        {'format_id': 'hls', 'acodec': 'aac', 'vcodec': 'none', 'ext': 'm4a',
         'url': 'https://media.invalid/playlist', 'protocol': 'm3u8_native'},
        *fake_info()['formats']]}
    chosen, menu = server.select_audio_format(info, None)
    assert chosen['format_id'] == '18'
    assert not menu


def dubbed_info():
    return {'title': 'Dubbed', 'formats': [
        {'format_id': '18', 'ext': 'mp4', 'url': 'https://media.invalid/prog',
         'acodec': 'aac', 'vcodec': 'h264', 'http_headers': {}},
        {'format_id': '251', 'ext': 'webm', 'url': 'https://media.invalid/orig',
         'acodec': 'opus', 'vcodec': 'none', 'abr': 130, 'language': None, 'http_headers': {}},
        {'format_id': '251-ar', 'ext': 'webm', 'url': 'https://media.invalid/ar',
         'acodec': 'opus', 'vcodec': 'none', 'abr': 128, 'language': 'ar', 'http_headers': {}},
        {'format_id': '251-en', 'ext': 'webm', 'url': 'https://media.invalid/en',
         'acodec': 'opus', 'vcodec': 'none', 'abr': 129, 'language': 'en-US', 'http_headers': {}},
    ]}


def test_audio_lang_selects_dubbed_track():
    chosen, menu = server.select_audio_format(dubbed_info(), None, 'ar')
    assert chosen['format_id'] == '251-ar'
    chosen, menu = server.select_audio_format(dubbed_info(), None, 'en-US')
    assert chosen['format_id'] == '251-en'


def test_audio_lang_unknown_falls_back_to_default():
    chosen, menu = server.select_audio_format(dubbed_info(), None, 'xx')
    assert chosen['format_id'] == '18'


def test_explicit_format_id_still_wins_over_audio_lang():
    chosen, menu = server.select_audio_format(dubbed_info(), '251', 'ar')
    assert chosen['format_id'] == '251'


def test_list_audio_languages_original_first():
    langs = server.list_audio_languages(dubbed_info()['formats'][1:])
    assert [l['code'] for l in langs] == [None, 'ar', 'en-US']
    assert langs[1]['format_id'] == '251-ar'


def test_collect_and_dedupe_keeps_dubbed_tracks():
    payload = server.collect_and_dedupe_formats(dubbed_info())
    ids = [f['format_id'] for f in payload['audio_formats']]
    assert '251' in ids and '251-ar' in ids and '251-en' in ids
    assert [l['code'] for l in payload['audio_languages']] == [None, 'ar', 'en-US']
