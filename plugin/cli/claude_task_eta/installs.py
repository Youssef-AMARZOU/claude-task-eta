"""What an install is doing: pip and uv say it in their output, pip's downloads
grow on disk, npm keeps a debug log, uv unpacks into its cache. Read-only, and nothing is guessed."""
from __future__ import annotations

import calendar
import contextlib
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional

from .parsers import Progress, clean, size

TOOLS = ("pip", "npm", "uv")
# After the name: .exe or .cmd, the end of a quoted path, then options such as "--no-cache" or "--prefix web".
_REST = r"(?:\.exe|\.cmd)?[\"']?\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*?"
_COMMAND = re.compile(rf"\b(?:(uv){_REST}(?:pip\s+install|sync|add)|(pip)(?:\d[\d.]*)?{_REST}(?:install|download)|"
                      rf"(npm){_REST}(?:install|i|ci|add|update|create))\b")
_FOUND = re.compile(r"^\s*(?:Collecting|Requirement already satisfied:) ([A-Za-z0-9._-]+)")
_PIP_FILE = re.compile(r"^\s*(Downloading|Using cached) (\S+) \(([\d.]+ ?[kMG]?B)\)$")
_PIP_END = re.compile(r"^\s*[━╸╺]+\s*([\d.]+)/([\d.]+) [kMG]?B")
_BUILD = re.compile(r"^\s*Building wheel for ([A-Za-z0-9._-]+)")
_PIP_INSTALL = re.compile(r"^Installing collected packages: (.+)")
_UV_FILE = re.compile(r"^\s*Downloading ([A-Za-z0-9._-]+) \(([\d.]+ ?[KMG]iB)\)$")
_UV_DONE = re.compile(r"^\s*Downloaded ([A-Za-z0-9._-]+)$")
_UV_FOUND = re.compile(r"^(Resolved|Prepared|Installed) (\d+) packages? in ")
_NPM_NAME = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d)_(\d\d)_(\d\d)_\d+Z-debug-0\.log")
_NPM_TITLE = re.compile(r"^\d+ verbose title npm (?:install|i|ci|add|update|create|init|exec)\b")
_NPM_RC = re.compile(r"^\d+ silly config load:file:(.+)[\\/]\.npmrc$")
_NPM_FOUND = re.compile(r"^\d+ silly placeDep \S+ (\S+@\S+) ")
_NPM_WANT = re.compile(r"^\d+ silly tarball no local data for (.+?)@(?:https?|file):")
_NPM_GOT = re.compile(r"^\d+ http (?:fetch GET 200|cache (?:.+?@)?)\s?(https?://\S+?)/-/\S+\.tgz ")
MAX_READ = 4 * 1024 * 1024
_claimed: Dict[Path, int] = {}  # one npm log tells about one command


def tool_of(command: str) -> str:
    """The installer that a command line starts, if any."""
    m = _COMMAND.search(command)
    return next(g for g in m.groups() if g) if m else ""


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", text)


def pretty(file: str) -> str:
    """scipy-1.18.1-cp313-....whl reads as scipy 1.18.1."""
    name = re.split(r"[\\/]", file)[-1]
    m = re.match(r"(.+?)-(\d[^-]*?)(?:-.*\.whl|\.whl|\.tar\.\w+|\.zip)$", name)
    return (f"{m[1]} {m[2]}" if m else name)[:60]


def temp_dirs() -> List[Path]:
    places = [tempfile.gettempdir(), os.environ.get("TMPDIR"), os.environ.get("TEMP")]
    if os.name != "nt":
        places.append("/tmp")
    return list(dict.fromkeys(Path(p) for p in places if p))


def npm_logs() -> List[Path]:
    places = [os.environ.get("npm_config_cache"), os.path.join(os.path.expanduser("~"), ".npm")]
    if os.environ.get("LOCALAPPDATA"):
        places.append(os.path.join(os.environ["LOCALAPPDATA"], "npm-cache"))
    return [p for place in places if place for p in (Path(place) / "_logs").glob("*-debug-0.log")]


def uv_caches() -> List[Path]:
    """uv's cache, and the short-lived ones that --no-cache makes in the temp folder."""
    home, local = os.path.expanduser("~"), os.environ.get("LOCALAPPDATA")
    places = [os.environ.get("UV_CACHE_DIR"), os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache"), "uv"),
              os.path.join(local, "uv", "cache") if local else None]
    found = [Path(p) for p in places if p]
    for folder in temp_dirs():
        found += [p for p in folder.glob(".tmp*") if (p / "CACHEDIR.TAG").exists()]
    return list(dict.fromkeys(found))


def _weigh(folder: str) -> int:
    """Bytes in a folder. Not from the listing: Windows only updates that once a file is closed."""
    total = 0
    for place, _, names in os.walk(folder):
        for name in names:
            with contextlib.suppress(OSError):
                total += os.stat(os.path.join(place, name)).st_size
    return total


def _package(folder: Path) -> str:
    """The name in "torch-2.16.0.dist-info", which each unpacked package holds."""
    name = next((p.name for p in folder.glob("*.dist-info")), "")
    return name[: -len(".dist-info")].replace("-", " ") if name else ""


class Install:
    """`feed` takes output lines, `look` checks the disk, `progress` sums up."""

    def __init__(self, path: Path) -> None:
        self.folder = path.parent.parent.parent.name.lower()  # the project, as Claude Code writes it
        self.tool = self.phase = ""  # find, download, build, install
        self.found: Dict[str, None] = {}
        self.files: Dict[str, dict] = {}  # in order: name, size, done, over
        self.current = ""
        self.count = 0  # packages being installed
        self.building = ""
        self.expect = ""
        self.born: Optional[float] = None
        self.looked = 0.0
        self.npm: Optional[Path] = None
        self.offset, self.rest = 0, b""
        self.wanted: Dict[str, None] = {}
        self.got: Dict[str, None] = {}
        self.guessed = False  # uv, followed on disk
        self.seen: Dict[str, tuple] = {}
        self.next_scan, self.quiet = 0.0, 0

    # --- output ---
    def feed(self, line: str) -> None:
        m = _PIP_FILE.match(line)
        if m and not (self.tool == "uv"):
            if m[2].endswith(".metadata"):
                self._phase("pip", "find")
                return
            self._finish()
            self._phase("pip", "download")
            name = re.split(r"[\\/]", m[2])[-1]
            total = size(m[3], 1000)
            cached = m[1] != "Downloading"
            self.files[name] = {"size": total, "done": total if cached else 0.0, "over": cached}
            self.current = "" if cached else name
            return
        m = _FOUND.match(line)
        if m:
            self._phase("pip", "find")
            self.found[m[1].lower()] = None
        elif _PIP_END.match(line) and self.current:
            m = _PIP_END.match(line)
            if m[1] == m[2]:
                self._finish()
        elif _BUILD.match(line):
            self._finish()
            self._phase("pip", "build")
            self.building = _BUILD.match(line)[1]
        elif _PIP_INSTALL.match(line):
            self._finish()
            self._phase("pip", "install")
            self.count = len(_PIP_INSTALL.match(line)[1].split(","))
        elif _UV_FOUND.match(line):
            m = _UV_FOUND.match(line)
            self.count = int(m[2])
            self._phase("uv", {"Resolved": "download"}.get(m[1], "install"))
        elif _UV_FILE.match(line):
            m = _UV_FILE.match(line)
            if self.guessed:  # its messages came after all: they say more
                self.files, self.current, self.guessed = {}, "", False
            self._phase("uv", "download")
            self.files[m[1]] = {"size": size(m[2]), "done": 0.0, "over": False}
        elif _UV_DONE.match(line) and self.tool == "uv":
            item = self.files.get(_UV_DONE.match(line)[1])
            if item:
                item.update(done=item["size"], over=True)

    def _phase(self, tool: str, phase: str) -> None:
        self.tool, self.phase = tool, phase

    def _finish(self) -> None:
        item = self.files.get(self.current)
        if item:
            item.update(done=item["size"] or item["done"], over=True)
        self.current = ""

    # --- disk ---
    def look(self, now: float, silent: bool) -> bool:
        """True when something moved since the last look."""
        if self.born is None:
            self.born = now - 15
        before = (self.phase, self.current, sum(f["done"] for f in self.files.values()), len(self.got), len(self.found))
        with contextlib.suppress(OSError):
            if self.tool == "pip" and self.current:
                self._measure()
            elif self.expect == "pip" and (silent or self.current):
                self._guess_pip(now)
            elif self.expect == "uv" and (self.guessed or not self.files and self.tool in ("", "uv")):
                self._guess_uv(now)
            if self.tool in ("", "npm"):
                self._read_npm(now)
        return before != (self.phase, self.current, sum(f["done"] for f in self.files.values()), len(self.got), len(self.found))

    def _measure(self) -> None:
        item, best = self.files[self.current], None
        for folder in temp_dirs():
            for path in folder.glob("pip-unpack-*/" + _literal(self.current)):
                with contextlib.suppress(OSError):
                    st = os.stat(path)
                    if best is None or st.st_mtime > best.st_mtime:
                        best = st
        if best:
            item["done"] = min(best.st_size, item["size"]) if item["size"] else best.st_size
        elif not item["size"] and item["done"]:
            self._finish()
            self._phase("pip", "install")

    def _guess_pip(self, now: float) -> None:
        """Its output is hidden (-q, | tail): only the files on disk are left."""
        if self.current:
            self._measure()
        newest = None
        for folder in temp_dirs():
            for path in folder.glob("pip-unpack-*/*"):
                with contextlib.suppress(OSError):
                    st = os.stat(path)
                    if (st.st_mtime >= now - 3 and os.stat(path.parent).st_mtime >= self.born
                            and path.suffix != ".metadata" and (not newest or st.st_mtime_ns > newest[0])):
                        newest = st.st_mtime_ns, path.name, st.st_size
        if newest and newest[1] != self.current:
            self._finish()
            self._phase("pip", "download")
            self.current = newest[1]
            self.files[self.current] = {"size": None, "done": float(newest[2]), "over": False}

    def _guess_uv(self, now: float) -> None:
        """Its messages are hidden or late. uv unpacks each package in a ".tmp" folder of its
        cache while it downloads, then moves it to "archive-v0"."""
        if now < self.next_scan:
            return
        began, going = time.perf_counter(), []
        for cache in uv_caches():
            for path in cache.glob(".tmp*"):
                with contextlib.suppress(OSError):
                    if path.is_dir() and os.stat(path).st_ctime >= self.born - 2:
                        parts = [(_weigh(str(p)), p.name) for p in path.iterdir()
                                 if p.is_dir() and p.name != "python"]  # uv's own scripts
                        if parts:
                            going.append((sum(w for w, _ in parts), _package(path) or max(parts)[1]))
            for path in cache.glob("archive-v0/*"):
                with contextlib.suppress(OSError):
                    if str(path) not in self.seen and os.stat(path).st_ctime >= self.born - 2:
                        name = _package(path)
                        if name:
                            self.seen[str(path)] = name, _weigh(str(path))
        self.next_scan = now + max(0.9, 5 * (time.perf_counter() - began))  # never a load on a slow disk
        if not going and not self.seen:
            return
        self.guessed = True
        self.files = {name: {"size": None, "done": float(done), "over": True} for name, done in self.seen.values()}
        for done, name in sorted(going):
            item = self.files.setdefault(name, {"size": None, "done": 0.0, "over": False})
            if not item["over"]:
                item["done"] += done  # several packages can share one folder name, such as "nvidia"
        self.current = max(going)[1] if going else ""
        self.count = len(self.seen)
        self.quiet = 0 if going else self.quiet + 1
        self._phase("uv", "install" if self.quiet > 1 else "download")

    def _read_npm(self, now: float) -> None:
        if not self.npm:
            if self.tool or now - self.looked < 1:
                return
            self.looked = now
            for path in npm_logs():
                m = _NPM_NAME.fullmatch(path.name)
                if (m and path not in _claimed and self.born - 2 <= calendar.timegm(tuple(map(int, m.groups()))) + 1
                        and self._is_ours(path)):
                    self.npm = path
                    _claimed[path] = id(self)
                    self._phase("npm", "find")
                    break
            else:
                return
        with open(self.npm, "rb") as f:
            f.seek(self.offset)
            data = f.read(MAX_READ)
        self.offset += len(data)
        *lines, self.rest = (self.rest + data).split(b"\n")
        for raw in lines:
            line = clean(raw[:2000].decode("utf-8", "replace"))
            m = _NPM_FOUND.match(line)
            if m:
                self.found[m[1]] = None
                continue
            m = _NPM_WANT.match(line)
            if m:
                self.wanted[m[1]] = None
                self.phase = "download"
                continue
            m = _NPM_GOT.match(line)
            if m:
                self.got[m[1].split("/", 3)[-1].replace("%2f", "/")] = None
        if self.wanted and len(self._done()) >= len(self.wanted):
            self.phase, self.count = "install", len(self.wanted)

    def _done(self) -> List[str]:
        return [name for name in self.wanted if name in self.got]

    def _is_ours(self, path: Path) -> bool:
        with open(path, "rb") as f:
            head = f.read(8192).decode("utf-8", "replace").splitlines()
        if not any(_NPM_TITLE.match(line) for line in head):
            return False
        if self.expect == "npm":
            return True
        folders = [slug(m[1]).lower() for m in map(_NPM_RC.match, head) if m]
        return any(f == self.folder or f.startswith(self.folder + "-") for f in folders)

    # --- result ---
    def progress(self) -> Optional[Progress]:
        if self.phase != "download":
            return None
        if self.tool == "npm":
            return Progress("npm", len(self._done()), len(self.wanted), None, "it", "npm")
        if self.guessed:
            return None  # how much is left is unknown, and unpacked sizes are not download sizes
        if self.tool == "uv":
            total = sum(f["size"] or 0 for f in self.files.values())
            done = sum(f["done"] or 0 for f in self.files.values())
            # uv tells when a file is over, not how far it is: no speed to derive.
            return Progress("uv", None, None, None, "%", "uv", 100 * done / total) if total else None
        item = self.files.get(self.current)
        return Progress("pip", item["done"], item["size"], None, "B", pretty(self.current)) if item else None

    def view(self) -> Optional[dict]:
        if not self.phase:
            return None
        files = [{"name": pretty(n) if self.tool == "pip" else n, **f} for n, f in self.files.items()]
        over = [f for f in files if f["over"]]
        return {
            "tool": self.tool, "phase": self.phase, "found": len(self.found) or self.count, "count": self.count,
            "building": self.building, "current": pretty(self.current) if self.current else "",
            "files": files[-30:], "over": len(self._done()) if self.tool == "npm" else len(over),
            "bytes": 0 if self.guessed else sum(f["done"] or 0 for f in files),
            "unpacked": sum(f["done"] for f in files) if self.guessed else 0, "wanted": len(self.wanted) or len(files),
        }


def _literal(name: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", name)
