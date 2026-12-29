"""`claude-task-eta run`: start a command, show its output and track it.

The command is the point: once it has started, a tracking problem never stops
it or changes its exit code.
"""
from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional

from . import runtime, runs, state
from .state import TaskEtaError, UsageError

GRACE = 5.0  # for a command to stop by itself before it is made to
_BATCH_UNSAFE = set('"%&|<>^!\r\n')


def new_session() -> str:
    return time.strftime("run-%Y%m%d-%H%M%S-") + secrets.token_hex(3)


def resolve(command: List[str]) -> List[str]:
    """The argv to start. Only Windows needs help to find .cmd and .bat files."""
    if os.name != "nt":
        return command
    found = shutil.which(command[0])
    if not found:
        return command
    if found.lower().endswith((".bat", ".cmd")) and any(_BATCH_UNSAFE & set(a) for a in command[1:]):
        # Windows runs these through cmd.exe, which would interpret such characters.
        raise UsageError(f"{Path(found).name} is a batch file: its arguments cannot contain "
                         "quotes, line breaks or any of % & | < > ^ !")
    return [found, *command[1:]]


class Child:
    def __init__(self, argv: List[str], session: str) -> None:
        env = {**os.environ, "CLAUDE_TASK_ETA_SESSION": session}
        # Python holds back its output when it goes to a pipe.
        env.setdefault("PYTHONUNBUFFERED", "1")
        if os.name == "nt":
            env.setdefault("PYTHONIOENCODING", "utf-8")
        # With a terminal, stay in its foreground group: the command may read
        # keys, and Ctrl+C reaches the whole group. Otherwise lead a new group.
        self.leads = os.name != "nt" and not _is_tty(0)
        self.proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, env=env,
                                     start_new_session=self.leads)

    def signal(self, number: int) -> None:
        with contextlib.suppress(OSError):
            if self.leads:
                os.killpg(self.proc.pid, number)
            else:
                self.proc.send_signal(number)

    def kill_tree(self) -> None:
        if os.name == "nt":
            tool = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run([str(tool), "/PID", str(self.proc.pid), "/T", "/F"], timeout=10,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            with contextlib.suppress(OSError):
                self.proc.kill()
        else:
            self.signal(signal.SIGKILL)


def _is_tty(fd: int) -> bool:
    try:
        return os.isatty(fd)
    except OSError:
        return False


class Stopper:
    """Turns Ctrl+C and termination signals into an orderly stop."""

    def __init__(self) -> None:
        self.number: Optional[int] = None
        self.count = 0
        self.old = {}
        for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
            number = getattr(signal, name, None)
            # A signal ignored on purpose, as under nohup, stays ignored.
            if number is not None and signal.getsignal(number) != signal.SIG_IGN:
                self.old[number] = signal.signal(number, self._note)

    def _note(self, number, frame) -> None:
        self.number = self.number or number
        self.count += 1

    def restore(self) -> None:
        for number, handler in self.old.items():
            signal.signal(number, handler)


def _wait(child: Child, stop: Stopper) -> int:
    since = None
    asked = False
    while True:
        try:
            code = child.proc.wait(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            pass
        if not stop.count:
            continue
        now = time.monotonic()
        if since is None:
            since = now
            # On a terminal, Ctrl+C has already reached the command.
            if child.leads or os.name != "nt" and stop.number != signal.SIGINT:
                child.signal(stop.number)
        elif stop.count > 1 or now - since > 2 * GRACE or os.name == "nt" and now - since > GRACE:
            child.kill_tree()
        elif now - since > GRACE and not asked:
            asked = True
            child.signal(signal.SIGTERM)
    if stop.count and child.leads:
        child.signal(signal.SIGKILL)  # whatever the command left behind
    return code


class ConsoleText:
    """Bytes to text for a Windows console: UTF-8, or the older code page many
    Windows tools still use when their output goes to a pipe."""

    def __init__(self, fallback: str = "oem") -> None:
        self.fallback = fallback
        self.rest = b""

    def decode(self, data: bytes) -> str:
        data, self.rest = self.rest + data, b""
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            if exc.reason == "unexpected end of data" and len(data) - exc.start < 4:
                self.rest = data[exc.start:]  # a character cut in two
                return data[:exc.start].decode("utf-8")
            return data.decode(self.fallback, "replace")


def _terminal(name: str):
    """A function that writes bytes to our own stdout or stderr."""
    stream = getattr(sys, name)
    if os.name == "nt" and stream.isatty():
        text = ConsoleText()

        def write(data: bytes) -> None:
            stream.write(text.decode(data))
            stream.flush()
        return write
    # Unbuffered: a daemon thread must not hold a buffer's lock at exit.
    # With PYTHONUNBUFFERED, `buffer` is already the raw file.
    raw = getattr(stream.buffer, "raw", stream.buffer)

    def write(data: bytes) -> None:
        while data:
            data = data[raw.write(data) or 0:]
    return write


def _pump(source, name: str, log: runs.Log) -> None:
    """Copy one stream, unchanged, to the terminal and to the log."""
    try:
        out = _terminal(name)
    except AttributeError:
        out = None
    while True:
        try:
            data = os.read(source.fileno(), 65536)
        except (OSError, ValueError):
            return
        if not data:
            return
        log.write(data)
        if out:
            try:
                out(data)
            except (OSError, ValueError):
                out = None  # its reader is gone: let the command finish


def _exit_code(code: int) -> int:
    if code < 0:
        return 128 - code  # ended by a signal: what a shell reports
    # Windows codes are unsigned, but Python exits with signed ones: same bits.
    return code - 2**32 if code > 0x7FFFFFFF else code


def _warn(exc: Exception) -> None:
    with contextlib.suppress(Exception):
        print(f"claude-task-eta: tracking problem: {exc}", file=sys.stderr, flush=True)


def _finish(session: str, code: Optional[int], message: str = "", interrupted: bool = False) -> None:
    try:
        state.finish_run(session, code, message, interrupted)
    except (TaskEtaError, OSError) as exc:
        _warn(exc)


def run(command: List[str], title: str, steps: Optional[str], session: Optional[str],
        serve: bool = True, lang: Optional[str] = None, bar: bool = False) -> int:
    argv = resolve(command)
    session = session or new_session()
    state.check_session(session)
    if steps is None:
        steps = " ".join(title.replace("|", "/").split())[:40] or title
    runs.prune()
    with runs.owned(session):
        state.init(session, title, steps, run=True, project=_project())
        state.start_step(session, 1)
        log = runs.Log(session)
        stop = Stopper()
        try:
            return _run(argv, session, log, stop, serve, lang, bar)
        finally:
            stop.restore()
            log.close()


def _project() -> str:
    from .tasks import project_name
    try:
        return project_name(os.getcwd())
    except OSError:
        return ""


def _run(argv, session, log, stop, serve, lang, bar) -> int:
    server = None
    if serve:
        try:
            server = runtime.start_serve(lang=lang)
        except (TaskEtaError, OSError) as exc:
            _warn(exc)
    if bar:
        from . import bar as window
        try:
            window.start(lang, wait=False)
        except (TaskEtaError, OSError) as exc:
            _warn(exc)
    try:
        child = Child(argv, session)
    except (OSError, ValueError) as exc:
        code = 126 if isinstance(exc, PermissionError) else 127
        reason = "command not found" if isinstance(exc, FileNotFoundError) else "the command could not start"
        _finish(session, code, reason)
        print(f"claude-task-eta: {reason}: {argv[0]}", file=sys.stderr)
        return code
    pumps = [threading.Thread(target=_pump, args=(child.proc.stdout, "stdout", log), daemon=True),
             threading.Thread(target=_pump, args=(child.proc.stderr, "stderr", log), daemon=True)]
    for p in pumps:
        p.start()
    try:
        code = _exit_code(_wait(child, stop))
    except BaseException:
        child.kill_tree()
        _finish(session, None, interrupted=True)
        raise
    # A program left in the background may keep the pipes open: do not wait for it.
    deadline = time.monotonic() + 2
    for p in pumps:
        p.join(max(0.0, deadline - time.monotonic()))
    if stop.count:
        _finish(session, None, interrupted=True)
        return 128 + int(stop.number)
    _finish(session, code)
    if server is not None and server.poll() not in (None, 0) and not runtime.running():
        _warn(TaskEtaError("the API server did not start: run `claude-task-eta serve` to see why"))
    return code
