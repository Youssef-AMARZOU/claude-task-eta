"""Logs of `claude-task-eta run`: <state folder>/runs/<session>.output.

The process that writes a log holds a lock beside it. A free lock therefore
means that the run is over, even if it crashed before saying so.
"""
from __future__ import annotations

import contextlib
import os
import stat
import threading
import time
from pathlib import Path
from typing import Optional

from . import state
from .state import SessionError, TaskEtaError

RETENTION = 10 * 60  # the same window as finished sessions in the API
MAX_LOG = 8 * 2**20
KEEP = 64 * 1024  # what stays at each end when a log is cut


def runs_dir() -> Path:
    return state.state_dir() / "runs"


def _ensure_dir() -> Path:
    state._ensure_dir()
    directory = runs_dir()
    directory.mkdir(mode=0o700, exist_ok=True)
    if not state._trusted(directory):
        raise TaskEtaError(f"refusing to use {directory}: it is a link or belongs to another user")
    return directory


def log_path(session: str) -> Optional[Path]:
    """The run's log if it is a plain file in our own folder, else None."""
    path = runs_dir() / f"{session}.output"
    try:
        if not state._trusted(path.parent.parent) or not state._trusted(path.parent):
            return None
        st = os.lstat(path)
    except OSError:
        return None
    link = getattr(st, "st_file_attributes", 0) & 0x400
    return path if stat.S_ISREG(st.st_mode) and not link else None


def _try_lock(path: Path, flags: int = 0) -> Optional[int]:
    """A descriptor that holds the lock, or None if another process does."""
    from .runtime import _try_lock as take

    fd = os.open(path, os.O_RDWR | flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if take(fd) and os.path.samestat(os.fstat(fd), os.lstat(path)):
            return fd  # still the file at that path: prune() may have removed it
    except FileNotFoundError:
        pass
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


@contextlib.contextmanager
def owned(session: str):
    path = _ensure_dir() / f"{session}.lock"
    # A viewer or prune() may hold it for an instant, only to look.
    deadline = time.monotonic() + 1.0
    while True:
        fd = _try_lock(path, os.O_CREAT)
        if fd is not None:
            break
        if time.monotonic() > deadline:
            raise SessionError(f"session {session} already has a command running")
        time.sleep(0.05)
    try:
        yield
    finally:
        os.close(fd)


def is_alive(session: str) -> bool:
    try:
        fd = _try_lock(runs_dir() / f"{session}.lock")
    except FileNotFoundError:
        return False
    except OSError:
        return True  # cannot tell: leave it alone
    if fd is None:
        return True
    os.close(fd)
    return False


class Log:
    """Bounded copy of the output. A failure here only ends the copy."""

    def __init__(self, session: str) -> None:
        path = _ensure_dir() / f"{session}.output"
        with contextlib.suppress(FileNotFoundError):
            # On Windows this fails for a moment while a viewer reads the file.
            state._retry(lambda: os.unlink(path), 2.0, (PermissionError,))
        flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        self.file = os.fdopen(os.open(path, flags, 0o600), "w+b", buffering=0)
        self.size = 0
        self.lock = threading.Lock()  # stdout and stderr share the file

    def write(self, data: bytes) -> None:
        with self.lock:
            try:
                if self.size + len(data) > MAX_LOG:
                    self._cut()
                self.file.write(data)
                self.size += len(data)
            except (OSError, ValueError):
                self.close()

    def _cut(self) -> None:
        """Keep the start, which holds facts such as a video's length, and the end."""
        self.file.seek(max(KEEP, self.size - KEEP))
        end = self.file.read(KEEP)
        self.file.truncate(KEEP)
        self.file.seek(KEEP)
        self.file.write(b"\n" + end)
        self.size = KEEP + 1 + len(end)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.file.close()


def prune(age: float = RETENTION) -> None:
    """Delete what finished runs left behind once `age` seconds have passed."""
    try:
        if not state._trusted(runs_dir()):
            return
        found = list(runs_dir().glob("*.output")) + list(runs_dir().glob("*.lock"))
    except OSError:
        return
    for session in {p.stem for p in found if state._SESSION.fullmatch(p.stem)}:
        with contextlib.suppress(OSError, TaskEtaError):
            _prune(session, age)


def _prune(session: str, age: float) -> None:
    log, lock = (runs_dir() / f"{session}{end}" for end in (".output", ".lock"))
    fd = _try_lock(lock, os.O_CREAT)
    if fd is None:
        return  # still running
    try:
        newest = max(os.lstat(p).st_mtime for p in (log, lock, state.state_dir() / f"{session}.json")
                     if os.path.lexists(p))
        if time.time() - newest < age:
            return
        current = None
        with contextlib.suppress(TaskEtaError):
            current = state.load(session)
        if current and current["run"]:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(state.state_dir() / f"{session}.json")
        if session.startswith("run-"):  # a name nobody will use again
            with contextlib.suppress(OSError):
                os.unlink(state.state_dir() / f"{session}.lock")
        with contextlib.suppress(FileNotFoundError):
            os.unlink(log)
        if os.name != "nt":
            os.unlink(lock)
    finally:
        os.close(fd)
    if os.name == "nt":  # Windows cannot delete a file that is open
        os.unlink(lock)
