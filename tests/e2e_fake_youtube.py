"""A stand-in for a YouTube watch page, served on www.youtube.com locally.

YouTube answers this machine's browser with "our systems have detected unusual
traffic", so the extension cannot be driven against the real site from here.
This page keeps the parts the content script actually keys on: the /watch?v=
URL, a <video> element, the #below #above-the-fold container the buttons are
injected into, and related-video links for a client-side navigation. Everything
else is deliberately absent.
"""

import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Stub watch page</title>
<style>
  body {{ font-family: sans-serif; margin: 0; }}
  #primary-inner {{ display: block; }}
  #below #above-the-fold {{ display: block; min-height: 60px; }}
  video {{ width: 640px; height: 360px; background: #000; }}
</style></head>
<body>
  <video id="movie_player" muted playsinline></video>
  <div id="primary-inner">
    <div id="below">
      <div id="above-the-fold"><h1 id="stub-title">Stub video {video_id}</h1></div>
      <div id="related">
        <a id="related-link" href="/watch?v={related_id}">related video</a>
      </div>
    </div>
  </div>
  <script>
    // A YouTube watch page keeps the same document across videos; the driver
    // reproduces that with pushState plus the events YouTube fires.
    window.__stubVideoId = "{video_id}";
  </script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path not in ("/watch", "/"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        video_id = (query.get("v") or ["dQw4w9WgXcQ"])[0]
        related = "9bZkp7q19f0" if video_id != "9bZkp7q19f0" else "dQw4w9WgXcQ"
        body = PAGE.format(video_id=video_id, related_id=related).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keep the run quiet
        return


def main():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/tmp/youtube-test/cert.pem", "/tmp/youtube-test/key.pem")
    server = ThreadingHTTPServer(("0.0.0.0", 8443), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
