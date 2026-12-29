"""Turn raw log lines into progress values. Pure functions, no I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def clean(text: str) -> str:
    """Strip escape sequences and control characters: logs are untrusted text."""
    return _CONTROL.sub("", _ANSI.sub("", text))


@dataclass
class Progress:
    tool: str
    done: Optional[float] = None
    total: Optional[float] = None
    speed: Optional[float] = None  # units per second; None = derive from `done`
    unit: str = "B"  # B (bytes), x (media seconds), it (items), % (percentage only)
    label: str = ""
    # Some tools print a rounded percentage that is finer than done/total.
    percent: Optional[float] = None

    def pct(self) -> Optional[float]:
        if self.percent is not None:
            return max(0.0, min(100.0, self.percent))
        if self.done is None or not self.total:
            return None
        return max(0.0, min(100.0, 100 * self.done / self.total))


@dataclass
class Context:
    """Facts learned from earlier lines of the same log."""

    media_total: Optional[float] = None
    wget_total: Optional[float] = None
    label: str = ""


_POW = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4, "P": 5}
_SIZE = re.compile(r"^([\d.]+)\s*([kKMGTP]?)(i?)B?$")


def size(text: str, base: int = 1024) -> Optional[float]:
    m = _SIZE.match(text.strip())
    if not m:
        return None
    try:
        return float(m[1]) * (1024 if m[3] else base) ** _POW[m[2].upper()]
    except ValueError:
        return None


def _clock(h: str, m: str, s: str) -> float:
    return int(h) * 3600 + int(m) * 60 + float(s)


def _basename(path: str) -> str:
    return re.split(r"[\\/]", path.strip().rstrip("\\/"))[-1]


_END = re.compile(r"^\[(?:exited with code (-?\d+)|killed)\]\s*$")


def parse_end(line: str) -> Optional[Tuple[str, Optional[int]]]:
    """Footer Claude Code was seen to append when a command ends. Undocumented."""
    m = _END.match(line)
    if not m:
        return None
    return ("killed", None) if m[1] is None else ("exited", int(m[1]))


_HASH_NAME = re.compile(r"([0-9a-f]{32,})(\.(?:part|tmp|incomplete))?", re.I)


def short_name(name: str) -> str:
    """Shorten names that are only a long hash, as download caches use."""
    m = _HASH_NAME.fullmatch(name)
    return f"{m[1][:6]}…{m[1][-4:]}{m[2] or ''}" if m else name


_ARIA_ITEM = re.compile(r"\[?#[0-9a-f]{6} ([\d.]+[KMGT]?i?B)/([\d.]+[KMGT]?i?B)(?:\((\d+)%\))?")
_ARIA_DL = re.compile(r"\bDL:([\d.]+[KMGT]?i?B)")


def _aria2(line: str, ctx: Context) -> Optional[Progress]:
    if line.startswith("FILE: "):
        name = re.sub(r"\s*\(\d+more\)$", "", line[6:])
        ctx.label = _basename(name)
        return None
    if "[#" not in line:
        return None
    items = _ARIA_ITEM.findall(line)
    if not items:
        return None
    done = sum(size(i[0]) or 0 for i in items)
    totals = [size(i[1]) or 0 for i in items]
    speeds = [size(s) or 0 for s in _ARIA_DL.findall(line)]
    percent = float(items[0][2]) if len(items) == 1 and items[0][2] else None
    return Progress("aria2c", done, sum(totals) if all(totals) else None,
                    sum(speeds) if speeds else 0.0, "B", ctx.label, percent)


_CURL_N = r"([\d.]+[kMGTP]?)"
_CURL = re.compile(
    rf"^\s*(\d+)\s+{_CURL_N}\s+(\d+)\s+{_CURL_N}\s+(\d+)\s+{_CURL_N}\s+{_CURL_N}\s+{_CURL_N}"
    rf"\s+[\d:dhms-]+\s+[\d:dhms-]+\s+[\d:dhms-]+\s+{_CURL_N}\s*$")
_CURL_BAR = re.compile(r"^#+\s+(\d+\.\d)%\s*$")


def _curl(line: str, ctx: Context) -> Optional[Progress]:
    m = _CURL.match(line)
    if m:
        total, received = size(m[2]) or 0, size(m[4]) or 0
        sent = size(m[6]) or 0
        return Progress("curl", received + sent, total or None, size(m[9]), "B",
                        percent=float(m[1]) if total else None)
    m = _CURL_BAR.match(line)
    return Progress("curl", float(m[1]), 100.0, None, "%") if m else None


_WGET_LEN = re.compile(r"^Length: (\d+)")
_WGET_DOT = re.compile(r"^\s*(\d+)K[ .,]+\s(\d+)%")
_WGET_BAR = re.compile(r"\s(\d+)%\[[=> +]*\]\s+([\d.]+[KMGT]?)\s+([\d.]+[KMGT]?)B/s")


def _wget(line: str, ctx: Context) -> Optional[Progress]:
    m = _WGET_LEN.match(line)
    if m:
        ctx.wget_total = float(m[1])
        return None
    m = _WGET_DOT.match(line)
    if m:
        # Per-row speeds describe 50 KB each, far too noisy: derive from bytes.
        done = float(m[1]) * 1024 if m[2] != "100" else ctx.wget_total
        return Progress("wget", done, ctx.wget_total, None, "B", percent=float(m[2]))
    m = _WGET_BAR.search(line)
    if m:
        return Progress("wget", size(m[2]), ctx.wget_total, size(m[3]), "B", percent=float(m[1]))
    return None


_FF_DUR = re.compile(r"^\s*Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)")
_FF_OUT = re.compile(r"^Output #0, .* to '(.*)':")
_FF_TIME = re.compile(r"\btime=\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)")
_FF_SPEED = re.compile(r"\bspeed=\s*([\d.]+(?:e[+-]?\d+)?)x")


def _ffmpeg(line: str, ctx: Context) -> Optional[Progress]:
    m = _FF_DUR.match(line)
    if m:
        ctx.media_total = max(ctx.media_total or 0, _clock(*m.groups())) or None
        return None
    m = _FF_OUT.match(line)
    if m:
        ctx.label = _basename(m[1])
        return None
    if "time=" not in line or "bitrate=" not in line:
        return None
    m = _FF_TIME.search(line)
    if not m:
        return None
    done, total = _clock(*m.groups()), ctx.media_total
    if total and done > total * 1.02:  # concat, loops, filters: the estimate is void
        total = ctx.media_total = None
    s = _FF_SPEED.search(line)
    return Progress("ffmpeg", done, total, float(s[1]) if s else None, "x", ctx.label)


_TQDM = re.compile(r"^(?:(.*?):\s*)?\s*(\d+)%\|[^|]*\|\s*([\d.]+)([kKMGTP]?)i?B?/([\d.]+)([kKMGTP]?)i?B?\s*\[(.*)\]")
_RATE = re.compile(r"([\d.]+)\s*([kKMGTP]?)(i?)([^\s,/\]]*)/s")
_RATE_INV = re.compile(r"([\d.]+)s/\S+")


def _tqdm(line: str, ctx: Context) -> Optional[Progress]:
    if "%|" not in line:
        return None
    m = _TQDM.match(line)
    if not m:
        return None
    done, total = size(m[3] + m[4], 1000), size(m[5] + m[6], 1000)
    unit, speed = "it", None
    r = _RATE.search(m[7])
    if r:
        unit = "B" if r[4] == "B" else "it"
        speed = size(r[1] + r[2] + r[3], 1000)
    else:
        r = _RATE_INV.search(m[7])
        if r and float(r[1]):
            speed = 1 / float(r[1])
    return Progress("tqdm", done, total, speed, unit, (m[1] or "").strip())


_PIP_NAME = re.compile(r"^\s*Downloading (\S+) \([\d.]+ [kMG]?B\)$")
_PIP_RAW = re.compile(r"^Progress (\d+) of (\d+)$")
_PIP_BAR = re.compile(r"^\s*[━╸╺]+\s*([\d.]+)/([\d.]+) ([kMG]?B)(?: ([\d.]+ [kMG]?B)/s)?")


def _pip(line: str, ctx: Context) -> Optional[Progress]:
    m = _PIP_NAME.match(line)
    if m:
        ctx.label = _basename(m[1])
        return None
    m = _PIP_RAW.match(line)
    if m:
        return Progress("pip", float(m[1]), float(m[2]) or None, None, "B", ctx.label)
    m = _PIP_BAR.match(line)
    if not m:
        return None
    return Progress("pip", size(m[1] + m[3], 1000), size(m[2] + m[3], 1000),
                    size(m[4], 1000) if m[4] else None, "B", ctx.label)


_PARSERS = (_aria2, _curl, _wget, _ffmpeg, _tqdm, _pip)


def parse_progress(line: str, ctx: Context) -> Optional[Progress]:
    if len(line) > 2000:
        return None
    for parser in _PARSERS:
        try:
            p = parser(line, ctx)
        except (ValueError, OverflowError):
            continue
        if p:
            p.label = short_name(p.label)[:80]
            return p
    return None
