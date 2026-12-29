"""Local web dashboard: standard library only, loopback only."""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .i18n import STRINGS, view
from .monitor import Monitor
from .progress import OWN_BANNER
from .state import TaskEtaError

PAGE = Path(__file__).with_name("index.html")


class Feed(threading.Thread):
    """Polls once a second for all connected pages."""

    def __init__(self, monitor: Monitor, lang: str) -> None:
        super().__init__(daemon=True)
        self.monitor, self.lang = monitor, lang
        self.cond = threading.Condition()
        self.version, self.payload = 0, ""
        self.tick()

    def tick(self) -> None:
        payload = json.dumps(view(self.monitor.poll(), self.lang))
        with self.cond:
            self.version, self.payload = self.version + 1, payload
            self.cond.notify_all()

    def run(self) -> None:
        while True:
            time.sleep(1)
            try:
                self.tick()
            except Exception as exc:  # keep serving: the next poll may succeed
                print(f"poll failed: {exc!r}", flush=True)


class Handler(BaseHTTPRequestHandler):
    feed: Feed
    timeout = 30

    def do_GET(self) -> None:
        port = self.server.server_address[1]
        # Refusing other Host names stops DNS rebinding from remote web pages.
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.send_error(403)
        elif self.path == "/":
            self.page()
        elif self.path == "/events":
            self.events()
        else:
            self.send_error(404)

    def page(self) -> None:
        nonce = secrets.token_urlsafe(16)
        html = (PAGE.read_text("utf-8").replace("__NONCE__", nonce)
                .replace("__LANG__", self.feed.lang)
                .replace("__STRINGS__", json.dumps(STRINGS[self.feed.lang]))).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
                         "frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(html)

    def events(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        seen = 0
        try:
            while True:
                with self.feed.cond:
                    self.feed.cond.wait_for(lambda: self.feed.version != seen, timeout=10)
                    seen, payload = self.feed.version, self.feed.payload
                self.wfile.write(f"data: {payload}\n\n".encode())
                self.wfile.flush()
        except OSError:
            pass  # the page was closed

    def log_message(self, *args) -> None:
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let two dashboards share one port.
    allow_reuse_address = os.name != "nt"


def make_server(monitor: Monitor, lang: str, port: int) -> Server:
    handler = type("BoundHandler", (Handler,), {})
    server = Server(("127.0.0.1", port), handler)
    handler.feed = Feed(monitor, lang)
    handler.feed.start()
    return server


def run(monitor: Monitor, lang: str, port: int, open_browser: bool) -> int:
    url = f"http://127.0.0.1:{port}"
    try:
        server = make_server(monitor, lang, port)
    except OSError as exc:
        raise TaskEtaError(f"port {port} is not available ({exc.strerror}). A dashboard may already "
                         f"be open at {url}; otherwise use --port") from None
    print(f"{OWN_BANNER} {url}  (Ctrl+C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0
