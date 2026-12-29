"""Read-only JSON API for the browser extension: loopback, token, no CORS."""
from __future__ import annotations

import hmac
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler
from typing import List, Optional

from .i18n import describe
from . import runs
from .monitor import Monitor
from .progress import ABANDONED, OWN_BANNER
from .runtime import get_token, single_instance
from .state import TaskEtaError, UsageError
from .web import Server

SCHEMA_VERSION = 1
RECENT = 10 * 60  # how long a finished session stays listed
ACTIVE = ("running", "slow", "stalled")

# Titles, labels and messages are free text, so they may hold paths.
_PATH = re.compile(r"""(?:[A-Za-z][\w+.-]*://|file:|[A-Za-z]:[\\/]|~[\\/]|\.{1,2}[\\/]|/[^\s/])[^\s"'<>|]*   # rooted
                       |[^\s"'<>|]*\\[^\s"'<>|]*                                       # any backslash
                       |[^\s"'<>|]+/[^\s"'<>|]*\.[A-Za-z]\w*                            # folder/name.ext
                       |[^\s"'<>|/]+/[^\s"'<>|/]+/[^\s"'<>|]*                           # a/b/c
                    """, re.X)


def hide_paths(text: str) -> str:
    return re.sub(r"(?<![\w.])(?:%s)" % _PATH.pattern, "…", text, flags=re.X)


def status_of(pipe: dict, task: Optional[dict]) -> str:
    """One of the five API statuses. A failure is `stopped`, never `done`."""
    if pipe["status"] != "running":
        return "done" if pipe["status"] == "done" else "stopped"
    return {"dip": "slow", "stalled": "stalled", "killed": "stopped", "failed": "stopped"}.get(
        task["state"] if task else "", "running")


def session_view(snap: dict, session: str, updated_at: float, lang: str) -> dict:
    pipe, task = snap["pipeline"], snap["task"]
    text, status = describe(snap, lang), status_of(pipe, task)
    current = next((i for i, s in enumerate(pipe["steps"]) if s["status"] in ("running", "failed")), None)
    percent = 100.0 if status == "done" else task["pct"] if task else None
    moving = task and status in ("running", "slow") and task["state"] in ("running", "dip")
    return {
        "session_id": session,
        "title": hide_paths(pipe["title"]),
        "status": status,
        "steps": [{"label": hide_paths(s["label"]), "state": s["status"]} for s in pipe["steps"]],
        "current_step_index": current,
        "percent": None if percent is None else round(percent, 1),
        "eta_seconds": round(task["eta"]) if moving and task["eta"] is not None else None,
        "speed_bps": round(task["speed"]) if moving and task["unit"] == "B" and task["speed"] is not None else None,
        "elapsed_seconds": round(pipe["elapsed"]),
        "detail_text": hide_paths(". ".join(x.rstrip(".") for x in (text["badge"], text["headline"], text["note"]) if x)),
        "updated_at": round(updated_at, 3),
    }


def state_view(monitor: Monitor, now: float, lang: str) -> dict:
    """Every active or recently finished session, newest first."""
    monitor.poll(now)
    found: List[dict] = []
    for session, pipe, tasks in monitor.each():
        updated = max([pipe["updated_at"]] + [t.last_output for t in tasks])
        live = any(t.live(now) for t in tasks)
        item = session_view({**monitor._show(pipe, tasks, now), "candidates": []}, session, min(updated, now), lang)
        live = live or pipe["run"] and pipe["status"] == "running"
        if live or now - updated < (ABANDONED if item["status"] in ACTIVE else RECENT):
            found.append(item)
    found.sort(key=lambda s: (-s["updated_at"], s["session_id"]))
    return {"schema_version": SCHEMA_VERSION, "generated_at": round(now, 3), "sessions": found}


class Feed(threading.Thread):
    """Polls once a second whoever asks, so averages never depend on requests."""

    def __init__(self, lang: str, idle_exit: float, stop) -> None:
        super().__init__(daemon=True)
        self.monitor, self.lang, self.idle_exit, self.stop = Monitor(), lang, idle_exit, stop
        self.closed = threading.Event()
        self.active_at = time.monotonic()
        self.payload = b""
        self.tick()

    def tick(self) -> None:
        view = state_view(self.monitor, time.time(), self.lang)
        self.payload = json.dumps(view).encode()
        if any(s["status"] in ACTIVE for s in view["sessions"]):
            self.active_at = time.monotonic()

    def run(self) -> None:
        while not self.closed.wait(1):
            try:
                self.tick()
            except Exception as exc:  # keep serving: the next poll may succeed
                print(f"poll failed: {type(exc).__name__}", flush=True)
            runs.prune()
            # Only tasks count as activity: an open tab must not keep this alive.
            if self.idle_exit and time.monotonic() - self.active_at >= self.idle_exit:
                runs.prune(runs.RETENTION - 5)  # the last run may be a moment younger
                self.stop()
                return


class Handler(BaseHTTPRequestHandler):
    feed: Feed
    token: bytes
    server_version, sys_version = "claude-task-eta", ""
    timeout = 10

    def answer(self) -> None:
        port = self.server.server_address[1]
        if self.headers.get_all("Host") not in ([f"127.0.0.1:{port}"], [f"localhost:{port}"]):
            self.reply(403, {"error": "forbidden"})  # DNS rebinding
        elif self.headers.get_all("Origin") is not None:
            # Web pages send one; an extension's worker with host permission does not.
            self.reply(403, {"error": "forbidden"})
        elif not self.authorized():
            self.reply(401, {"error": "unauthorized"}, {"WWW-Authenticate": "Bearer"})
        elif self.path != "/v1/state":
            self.reply(404, {"error": "not found"})
        elif self.command != "GET":
            self.reply(405, {"error": "read-only"}, {"Allow": "GET"})
        else:
            self.reply(200, self.feed.payload)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = answer

    def authorized(self) -> bool:
        values = self.headers.get_all("Authorization") or []
        scheme, _, given = values[0].partition(" ") if len(values) == 1 else ("", "", "")
        # Bytes: compare_digest refuses text that is not ASCII.
        same = hmac.compare_digest(given.strip().encode("utf-8", "surrogateescape"), self.token)
        return same and scheme.lower() == "bearer"

    def reply(self, code: int, body, headers: Optional[dict] = None) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for name, value in {"Content-Type": "application/json", "Content-Length": str(len(data)),
                            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                            **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


def check_host(host: str) -> None:
    if host not in ("127.0.0.1", "localhost"):
        raise UsageError("serve only listens on this computer: --host must be 127.0.0.1")


def make_server(port: int, token: str, lang: str = "en", idle_exit: float = 0, host: str = "127.0.0.1") -> Server:
    check_host(host)
    handler = type("BoundHandler", (Handler,), {"token": token.encode()})
    server = Server(("127.0.0.1", port), handler)
    try:
        handler.feed = Feed(lang, idle_exit, server.shutdown)
    except BaseException:
        server.server_close()
        raise
    return server


def run(host: str, port: int, lang: str, idle_exit: float) -> int:
    check_host(host)
    with single_instance() as publish:
        try:
            server = make_server(port, get_token(), lang, idle_exit)
        except OSError as exc:
            raise TaskEtaError(f"port {port} is not available ({exc.strerror}): use --port") from None
        feed = server.RequestHandlerClass.feed
        try:
            publish(port)
            print(f"{OWN_BANNER} http://127.0.0.1:{port}/v1/state  (Ctrl+C to stop)", flush=True)
            feed.start()
            server.serve_forever()
        finally:
            feed.closed.set()
            server.server_close()
    return 0
