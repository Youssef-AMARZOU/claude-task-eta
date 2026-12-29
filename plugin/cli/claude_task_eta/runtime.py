"""Files and processes behind `serve`: its token, its lock and its launch."""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

from .state import TaskEtaError, UsageError

DEFAULT_PORT = 8766
ENSURED_IDLE_EXIT = 600
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def data_dir() -> Path:
    """Private folder for the token: never the shared temp folder."""
    custom = os.environ.get("CLAUDE_TASK_ETA_DIR")
    if custom:
        return Path(os.path.abspath(custom))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "claude-task-eta"
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local" / "state") / "claude-task-eta"


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _ensure_dir() -> Path:
    directory = data_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = os.lstat(directory)
    if _is_link(st) or os.name != "nt" and st.st_uid != os.getuid():
        raise TaskEtaError(f"refusing to use {directory}: it is a link or belongs to another user")
    return directory


def _temp(directory: Path, text: str) -> str:
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)  # mode 0600
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return tmp


def token_path() -> Path:
    return data_dir() / "serve-token"


def _read_token(path: Path) -> str:
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode) or _is_link(st):
        raise TaskEtaError(f"refusing {path}: it is not a regular file")
    if os.name != "nt":
        if st.st_uid != os.getuid():
            raise TaskEtaError(f"refusing {path}: it belongs to another user")
        if st.st_mode & 0o077:
            os.chmod(path, 0o600)
    token = path.read_text("ascii", errors="replace").strip()
    if not _TOKEN.fullmatch(token):
        raise TaskEtaError(f"the token in {path} is damaged: delete that file, then try again")
    return token


def get_token() -> str:
    """The install's token, created on first use."""
    path = token_path()
    try:
        return _read_token(path)
    except FileNotFoundError:
        tmp = _temp(_ensure_dir(), secrets.token_urlsafe(32))
    try:
        # Neither call replaces an existing file, so two first runs agree on one token.
        if os.name == "nt":
            os.rename(tmp, path)
        else:
            os.link(tmp, path)
    except FileExistsError:
        pass
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
    return _read_token(path)


def write_extension_file(dest: str, port: int) -> Path:
    """Write token.json, replacing only an earlier one of ours."""
    path = Path(os.path.abspath(dest))
    if path.is_dir():
        path = path / "token.json"
    if path.suffix.lower() != ".json":
        raise UsageError("--dest must be an existing folder or a .json file")
    if not path.parent.is_dir():
        raise UsageError(f"folder not found: {path.parent}")
    if os.path.lexists(path):
        st = os.lstat(path)
        if _is_link(st) or not stat.S_ISREG(st.st_mode):
            raise UsageError(f"refusing to replace {path}: it is not a regular file")
        try:
            ours = st.st_size < 1000 and set(json.loads(path.read_text("utf-8"))) == {"port", "token"}
        except (ValueError, TypeError):
            ours = False
        if not ours:
            raise UsageError(f"refusing to replace {path}: claude-task-eta did not write it")
    tmp = _temp(path.parent, json.dumps({"port": port, "token": get_token()}) + "\n")
    try:
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    return path


# One server per user. The system frees the lock if the server crashes, so
# there is no stale PID to clean up; the PID file only informs.

def _try_lock(fd: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (BlockingIOError, PermissionError):
        return False


def _open_lock() -> int:
    return os.open(_ensure_dir() / "serve.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)


def _info() -> Optional[dict]:
    try:
        raw = json.loads((data_dir() / "serve.pid").read_text("ascii"))
        return {"pid": int(raw["pid"]), "port": int(raw["port"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


@contextlib.contextmanager
def single_instance():
    """Hold the server lock. Yields a function that publishes the port."""
    fd = _open_lock()
    pid_file = data_dir() / "serve.pid"
    published = False
    try:
        # Another command may hold the lock for an instant, only to look.
        deadline = time.monotonic() + 1.0
        while not _try_lock(fd):
            if time.monotonic() > deadline:
                info = _info()
                where = f" (PID {info['pid']}, port {info['port']})" if info else ""
                raise TaskEtaError(f"a server is already running{where}")
            time.sleep(0.05)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(pid_file)

        def publish(port: int) -> None:
            nonlocal published
            published = True
            os.replace(_temp(pid_file.parent, json.dumps({"pid": os.getpid(), "port": port})), pid_file)

        yield publish
    finally:
        if published:
            with contextlib.suppress(OSError):
                os.unlink(pid_file)
        os.close(fd)  # also frees the lock


def running() -> Optional[dict]:
    """The live server's PID and port, or None."""
    try:
        fd = os.open(data_dir() / "serve.lock", os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        return None if _try_lock(fd) else _info()
    finally:
        os.close(fd)


def _launch(port: int, idle_exit: int, lang: Optional[str] = None) -> subprocess.Popen:
    return launch(["serve", "--port", str(port), "--idle-exit", str(idle_exit), *(["--lang", lang] if lang else [])])


def launch(arguments: list) -> subprocess.Popen:
    """Run one of our own commands in the background, without a console window."""
    argv = [sys.executable, "-m", "claude_task_eta", *arguments]
    # Relative folders would mean something else from the new process's own folder.
    env = {**os.environ, **{k: os.path.abspath(os.environ[k]) for k in
                            ("CLAUDE_TASK_ETA_DIR", "CLAUDE_CODE_TMPDIR") if os.environ.get(k)}}
    # The folder matters: `-m` imports from it first, and Windows keeps it busy.
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   cwd=str(_ensure_dir()), env=env)
    if os.name != "nt":
        return subprocess.Popen(argv, start_new_session=True, **options)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # Outlive the shell that ran this command, where its job allows it.
        return subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
    except PermissionError:
        return subprocess.Popen(argv, creationflags=flags, **options)


def start_serve(lang: Optional[str] = None) -> Optional[subprocess.Popen]:
    """Like ensure_serve, without waiting: a command must not start later for it."""
    return None if running() else _launch(DEFAULT_PORT, ENSURED_IDLE_EXIT, lang)


def ensure_serve(port: int = DEFAULT_PORT, idle_exit: int = ENSURED_IDLE_EXIT, lang: Optional[str] = None) -> dict:
    """Start a hidden server unless one is running; return its PID and port."""
    found = running()
    if found:
        return found
    child = _launch(port, idle_exit, lang)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        ended = child.poll() is not None
        found = running()  # ours, or one that another command started first
        if found:
            return found
        if ended:
            break
        time.sleep(0.05)
    raise TaskEtaError(f"the server did not start: run `claude-task-eta serve --port {port}` to see why")
