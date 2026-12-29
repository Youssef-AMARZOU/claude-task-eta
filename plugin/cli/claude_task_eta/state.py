"""Control plane: one small JSON file per Claude Code session.

Writers take an exclusive lock on a sibling `.lock` file, then replace the
state file atomically. Readers need no lock.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from typing import Callable, List, Optional

from .parsers import clean

SCHEMA_VERSION = 1
MAX_STEPS, MAX_LOGS = 12, 50
LOCK_TIMEOUT = 5.0
STATUSES = ("running", "done", "failed")
STEP_STATUSES = ("pending",) + STATUSES
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


class TaskEtaError(Exception):
    """An error for the user, with the exit code it maps to."""

    code = 1


class UsageError(TaskEtaError):
    code = 2


class SessionError(TaskEtaError):
    code = 3


class StateError(TaskEtaError):
    code = 4


def check_session(session: str) -> str:
    # The ID becomes a file name, so it must not be able to leave the folder.
    if not _SESSION.fullmatch(session):
        raise UsageError(f"invalid session ID: {clean(session)[:60]!r}")
    return session


def state_dir() -> Path:
    custom = os.environ.get("CLAUDE_TASK_ETA_DIR")
    if custom:
        return Path(os.path.abspath(custom))
    if os.name == "nt":
        return Path(tempfile.gettempdir()) / "claude-task-eta"
    # Not $TMPDIR: sandboxed commands may get a different one than the viewer.
    return Path("/tmp") / f"claude-task-eta-{os.getuid()}"


def _trusted(directory: Path) -> bool:
    """Refuse a folder another user could have planted in a shared /tmp."""
    st = os.lstat(directory)
    if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
        return False
    return os.name == "nt" or st.st_uid == os.getuid()


def _ensure_dir() -> Path:
    directory = state_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _trusted(directory):
        raise TaskEtaError(f"refusing to use {directory}: it is a link or belongs to another user")
    return directory


def _retry(action: Callable, timeout: float, busy: tuple):
    deadline, delay = time.monotonic() + timeout, 0.005
    while True:
        try:
            return action()
        except busy:
            if time.monotonic() + delay > deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.1)


@contextlib.contextmanager
def locked(session: str, timeout: float = LOCK_TIMEOUT):
    path = _ensure_dir() / f"{session}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            def take() -> None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

            def release() -> None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def take() -> None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release() -> None:
                fcntl.flock(fd, fcntl.LOCK_UN)
        try:
            _retry(take, timeout, (BlockingIOError, PermissionError))
        except (BlockingIOError, PermissionError):
            raise TaskEtaError(f"state of session {session} is locked by another command") from None
        try:
            yield
        finally:
            release()
    finally:
        os.close(fd)


def _write(session: str, state: dict) -> None:
    directory = state_dir()
    fd, tmp = tempfile.mkstemp(prefix=f".{session}.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        # On Windows this fails while a viewer has the file open for a moment.
        _retry(lambda: os.replace(tmp, directory / f"{session}.json"), 2.0, (PermissionError,))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _text(value, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError("expected text")
    return " ".join(clean(value).split())[:limit]


def _validate(raw, session: str) -> dict:
    if not isinstance(raw, dict) or not isinstance(raw.get("schema_version"), int):
        raise ValueError("not a state file")
    if raw["schema_version"] != SCHEMA_VERSION:
        raise StateError(f"state of session {session} uses schema {raw['schema_version']}, "
                         f"this version reads {SCHEMA_VERSION}: upgrade claude-task-eta")
    steps = []
    for s in raw["steps"][:MAX_STEPS]:
        if s["status"] not in STEP_STATUSES or not all(isinstance(p, str) for p in s["logs"]):
            raise ValueError("bad step")
        steps.append({"label": _text(s["label"], 40), "status": s["status"], "logs": s["logs"][-MAX_LOGS:]})
    if raw["status"] not in STATUSES or not steps:
        raise ValueError("bad status")
    run = raw.get("run")  # only for pipelines started by `run`
    if run is not None:
        code = run["exit_code"]
        if code is not None and type(code) is not int or type(run["interrupted"]) is not bool:
            raise ValueError("bad run")
        run = {"exit_code": code, "interrupted": run["interrupted"],
               "project": _text(run.get("project") or "", 60)}
    return {
        "schema_version": SCHEMA_VERSION, "session_id": session, "run": run, "revision": int(raw["revision"]),
        "title": _text(raw["title"], 100), "status": raw["status"], "message": _text(raw["message"], 160),
        "created_at": float(raw["created_at"]), "updated_at": float(raw["updated_at"]), "steps": steps,
    }


def _read(path: Path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load(session: str) -> Optional[dict]:
    """Read and validate a state; None if there is none."""
    check_session(session)
    path = state_dir() / f"{session}.json"
    try:
        if not _trusted(path.parent):
            return None
        # On Windows this fails for a moment while a writer replaces the file.
        return _validate(_retry(lambda: _read(path), 0.5, (PermissionError,)), session)
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise StateError(f"state of session {session} is corrupt: run init again") from exc


def sessions() -> List[str]:
    try:
        directory = state_dir()
        if not _trusted(directory):
            return []
        return [p.stem for p in directory.glob("*.json") if _SESSION.fullmatch(p.stem)]
    except OSError:
        return []


def _update(session: str, change: Callable[[dict], None], timeout: float = LOCK_TIMEOUT) -> dict:
    check_session(session)
    with locked(session, timeout):
        state = load(session)
        if state is None:
            raise StateError(f"no pipeline for session {session}: run init first")
        change(state)
        state["revision"] += 1
        state["updated_at"] = time.time()
        _write(session, state)
    return state


def current(state: dict) -> Optional[int]:
    """1-based number of the running step."""
    for number, step in enumerate(state["steps"], 1):
        if step["status"] == "running":
            return number
    return None


def _step(state: dict, number: int) -> dict:
    count = len(state["steps"])
    if not 1 <= number <= count:
        raise UsageError(f"step {number} is out of range: steps are numbered from 1, "
                         f"and this pipeline has {count}")
    return state["steps"][number - 1]


def init(session: str, title: str, steps: str, run: bool = False, project: str = "") -> dict:
    check_session(session)
    title = _text(title, 100)
    labels = [_text(s, 40) for s in steps.split("|")]
    if not title:
        raise UsageError("--title is empty")
    if not all(labels):
        raise UsageError('--steps needs labels separated by "|", such as "Download|Render"')
    if len(labels) > MAX_STEPS:
        raise UsageError(f"--steps accepts at most {MAX_STEPS} steps")
    now = time.time()
    state = {
        "schema_version": SCHEMA_VERSION, "session_id": session, "revision": 1, "title": title,
        "status": "running", "message": "", "created_at": now, "updated_at": now,
        "steps": [{"label": label, "status": "pending", "logs": []} for label in labels],
        "run": {"exit_code": None, "interrupted": False, "project": _text(project, 60)} if run else None,
    }
    with locked(session):
        _write(session, state)
    return state


def start_step(session: str, number: int, label: Optional[str] = None) -> dict:
    def change(state: dict) -> None:
        target = _step(state, number)
        for step in state["steps"][:number - 1]:
            if step["status"] == "running":
                step["status"] = "done"
        for step in state["steps"][number:]:  # going back: later steps start over
            step.update(status="pending", logs=[])
        target["status"] = "running"
        if label is not None:
            target["label"] = _text(label, 40) or target["label"]
        state.update(status="running", message="")

    return _update(session, change)


def attach(session: str, path: Path, number: Optional[int] = None, timeout: float = LOCK_TIMEOUT) -> dict:
    """`path` must already have been checked by logs.check_log."""

    def change(state: dict) -> None:
        target = number if number is not None else current(state)
        if target is None:
            raise UsageError("no step is running: run step N first, or pass --step N (numbered from 1)")
        logs = _step(state, target)["logs"]
        if str(path) in logs:
            logs.remove(str(path))
        logs.append(str(path))
        del logs[:-MAX_LOGS]

    return _update(session, change, timeout)


def finish(session: str, status: str, message: str = "") -> dict:
    def change(state: dict) -> None:
        for step in state["steps"]:
            if step["status"] == "running":
                step["status"] = status
        state.update(status=status, message=_text(message, 160))

    return _update(session, change)


def end_run(state: dict, code: Optional[int], message: str = "", interrupted: bool = False) -> None:
    """Record how a `run` command ended: its exit code decides, whatever it announced."""
    steps = state["steps"]
    if code == 0:
        for step in steps:
            step["status"] = "done"
    else:
        open_steps = [s for s in steps if s["status"] == "running"] or [s for s in steps if s["status"] != "done"]
        (open_steps or steps[-1:])[0]["status"] = "failed"
    state.update(status="done" if code == 0 else "failed", message=_text(message, 160) or state["message"],
                 run={**(state.get("run") or {"project": ""}), "exit_code": code, "interrupted": interrupted})


def finish_run(session: str, code: Optional[int], message: str = "", interrupted: bool = False) -> dict:
    return _update(session, lambda s: end_run(s, code, message, interrupted))
