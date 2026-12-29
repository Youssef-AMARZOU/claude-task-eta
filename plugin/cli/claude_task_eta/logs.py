"""Telemetry plane: find Claude Code task logs and tail them, read-only."""
from __future__ import annotations

import codecs
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Tuple

from .state import UsageError

HEAD, TAIL = 64 * 1024, 256 * 1024
MAX_AGE = 12 * 3600
_SPLIT = re.compile(r"[\r\n]+")  # progress bars redraw with \r, others end with \n


def is_link(path) -> bool:
    """True for symlinks and for Windows reparse points such as junctions."""
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def task_roots() -> List[Path]:
    """Existing <temp>/claude-{uid} folders (<temp>\\claude on Windows), resolved."""
    override = os.environ.get("CLAUDE_CODE_TMPDIR")
    if override:
        bases = [override]
    elif os.name == "nt":
        bases = [tempfile.gettempdir()]
    elif sys.platform == "darwin":
        bases = ["/tmp"]
    else:
        bases = [tempfile.gettempdir(), "/tmp"]
    name = "claude" if os.name == "nt" else f"claude-{os.getuid()}"
    roots: List[Path] = []
    for base in bases:
        root = Path(base) / name
        try:
            if is_link(root) or not root.is_dir():
                continue
            # /tmp is shared: never use a folder planted by another user.
            if os.name != "nt" and os.stat(root).st_uid != os.getuid():
                continue
        except OSError:
            continue
        real = Path(os.path.realpath(root))
        if real not in roots:
            roots.append(real)
    return roots


def session_of(path: Path) -> str:
    return path.parent.parent.name


def find_logs(session: Optional[str] = None) -> List[Path]:
    """Recent logs at exactly <root>/<project>/<session>/tasks/*.output."""
    found = []
    for root in task_roots():
        for path in root.glob("*/*/tasks/*.output"):
            if session and session_of(path) != session:
                continue
            try:
                # Subagent logs are links to full transcripts: private, not progress.
                if is_link(path) or time.time() - os.stat(path).st_mtime > MAX_AGE:
                    continue
            except OSError:
                continue
            found.append(path)
    return found


def check_log(value: str) -> Path:
    """Accept only a real task log inside Claude Code's own temp folder."""
    path = Path(os.path.abspath(value))  # also collapses any ".."
    for root in task_roots():
        try:
            # Compare folders, not text: one folder can have several spellings
            # (8.3 names on Windows, /tmp and /private/tmp on macOS).
            if len(path.parents) < 4 or not os.path.samefile(path.parents[3], root):
                continue
        except OSError:
            continue
        target = root
        try:
            for part in path.parts[-4:]:
                target = target / part
                if is_link(target):
                    raise UsageError("refusing this log: its path goes through a link")
            if not stat.S_ISREG(os.lstat(target).st_mode):
                raise UsageError("refusing this log: it is not a regular file")
            # No link is left, so this only restores the full names.
            target = Path(os.path.realpath(target))
            parts = target.relative_to(root).parts
        except OSError:
            raise UsageError(f"log not found: {target}") from None
        except ValueError:
            break
        if len(parts) == 4 and parts[2] == "tasks" and parts[3].endswith(".output"):
            return target
    raise UsageError("refusing this log: it is not a Claude Code task log "
                     "(<claude temp>/<project>/<session>/tasks/<id>.output)")


class Tail:
    """Incremental reader. The file is closed between polls so that Claude Code
    can still delete it on Windows."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._reset()

    def _reset(self) -> None:
        self.offset = 0
        self.seen = None  # (size, write time) when last read
        self.last_bytes = b""
        self.partial = ""
        self.settled = True
        self.is_transcript = False
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def poll(self) -> Tuple[List[str], float, bool]:
        """Return (new lines, modification time, whether the file grew)."""
        # Opening a log can stop Claude Code from deleting it on Windows at that
        # instant, so leave it closed unless something changed.
        now = os.lstat(self.path)
        if self.seen == (now.st_size, now.st_mtime_ns):
            return self._settle(), now.st_mtime, False
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(self.path, flags | getattr(os, "O_NONBLOCK", 0)), "rb") as f:
            # fstat is exact, while Windows directory entries lag behind.
            st = os.fstat(f.fileno())
            same_size = st.st_size == self.offset
            if st.st_size < self.offset or same_size and not self._ends_as_before(f):
                self._reset()  # rewritten: start over
            self.seen = (st.st_size, st.st_mtime_ns)
            if st.st_size == self.offset:
                return self._settle(), st.st_mtime, False
            lines: List[str] = []
            f.seek(self.offset)
            if self.offset == 0:
                head = f.read(HEAD)
                self.is_transcript = head.lstrip().startswith(b'{"')
                lines += self._split(head)
            if st.st_size - f.tell() > TAIL:
                f.seek(st.st_size - TAIL)
                self.partial = ""
                self.decoder.reset()
                chunk = f.read(TAIL)
                cut = re.search(rb"[\r\n]", chunk)
                chunk = chunk[cut.end():] if cut else b""
            else:
                chunk = f.read(TAIL)
            lines += self._split(chunk)
            self.offset = f.tell()
            f.seek(max(0, self.offset - 4096))
            self.last_bytes = f.read(self.offset - f.tell())
            return lines, st.st_mtime, True

    def _settle(self) -> List[str]:
        """A redraw such as tqdm's has no line end: use it once it settles."""
        if not self.partial or self.settled:
            return []
        self.settled = True
        return [self.partial]

    def _ends_as_before(self, f) -> bool:
        f.seek(self.offset - len(self.last_bytes))
        return f.read(len(self.last_bytes)) == self.last_bytes

    def _split(self, chunk: bytes) -> List[str]:
        lines = _SPLIT.split(self.partial + self.decoder.decode(chunk))
        self.partial = lines.pop()[-4000:]
        self.settled = False
        return lines
