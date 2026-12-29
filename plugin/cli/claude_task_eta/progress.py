"""Summarise one log: smoothed speed, time left, dips and stalls."""
from __future__ import annotations

import math
import statistics
from collections import deque
from pathlib import Path
from typing import Optional

from .installs import Install
from .logs import Tail
from .parsers import Context, Progress, clean, parse_end, parse_progress

AVG_WINDOW = 30.0
BASELINE_WINDOW = 120.0
STALL_AFTER = 20.0
DIP_RATIO = 0.35
ABANDONED = 30 * 60
MAX_POINTS = 64  # two minutes of history at one poll every 2 seconds
OWN_BANNER = "[claude-task-eta]"


class Task:
    def __init__(self, path: Path, own: bool = False) -> None:
        self.path = path
        self.own = own  # written by `run`: the state says how it ended
        self.over = False  # that run has ended
        self.tail = Tail(path)
        self.ctx = Context()
        self.progress: Optional[Progress] = None
        self.end = None  # ("exited", code) or ("killed", None)
        self.ignored = False
        self.install = Install(path)
        self.samples: deque = deque(maxlen=2000)  # (time, speed), oldest first
        self.spark: deque = deque(maxlen=90)
        self.max_gap = 0.0
        self.last_point = None  # (time, done), used to derive a speed
        self.last_output = self.last_advance = 0.0

    def poll(self, now: float) -> None:
        first = not self.tail.offset
        restored = self.last_output
        lines, mtime, grew = self.tail.poll()
        # What a log already held when we opened it dates from its last write.
        when = min(now, mtime) if first else now
        if grew or first:
            self.last_output = when
        if first and not restored:
            self.last_advance = when
        if self.tail.is_transcript and not self.own:
            self.ignored = True
            return
        if self.install.born is None and not self.tail.offset:
            self.install.born = mtime  # still empty: written when the command started
        last = None
        for raw in lines:
            line = clean(raw)
            if not line.strip():
                continue
            # Only a footer that nothing follows counts: a command may print one too.
            self.end = None if self.own else parse_end(line)
            if not self.own and line.startswith(OWN_BANNER):
                self.ignored = True
            self.install.feed(line)
            last = parse_progress(line, self.ctx) or last
        if not self.end and not self.over:
            if self.install.look(now, not self.tail.offset) and not first:
                self.last_output = now
        if self.install.phase:
            when = now  # read on the disk just now, whatever the log says
            last = self.install.progress()
            if not last and self.progress:
                self.forget()  # no download any more: its figures are over
        if restored and first and when <= restored and not self.install.phase:
            self.progress = last or self.progress  # nothing new since the saved history
            return
        # One poll is one point in time, however many redraws it contained.
        if last:
            self._record(last, when)

    def _record(self, p: Progress, now: float) -> None:
        old = self.progress
        if old and (old.tool, old.unit, old.label) != (p.tool, p.unit, p.label):
            self.samples.clear()
            self.spark.clear()
            self.last_point, self.max_gap, old = None, 0.0, None
        speed = p.speed
        if speed is None and p.done is not None:
            if self.last_point and now > self.last_point[0]:
                speed = max(0.0, (p.done - self.last_point[1]) / (now - self.last_point[0]))
            self.last_point = (now, p.done)
        moved = old is None or p.done != old.done or p.percent != old.percent
        # Sizes are rounded (0.1 GiB steps), so a reported speed also counts.
        if moved or (p.unit == "B" and p.speed):
            if old:
                self.max_gap = max(self.max_gap * 0.95, now - self.last_advance)
            self.last_advance = now
        if speed is not None:
            self.samples.append((now, speed))
            self.spark.append(speed)
        self.progress = p

    def _mean(self, now: float, window: float) -> Optional[float]:
        values = [s for t, s in self.samples if t >= now - window]
        if values:
            return sum(values) / len(values)
        return self.samples[-1][1] if self.samples else None

    def state(self, now: float) -> str:
        if self.end:
            kind, code = self.end
            return "killed" if kind == "killed" else "failed" if code else "done"
        if not self.progress:
            return "active"
        pct = self.progress.pct()
        if pct is not None and pct >= 100 and self.install.phase:
            return "running"  # one file is over, not the install
        if pct is not None and pct >= 100:
            # The footer is not guaranteed: do not wait for it forever.
            return "complete" if now - self.last_output > STALL_AFTER else "finishing"
        if now - self.last_advance > max(STALL_AFTER, min(600.0, 3 * self.max_gap)):
            return "stalled"
        if self.progress.unit == "B":
            base = [s for t, s in self.samples if t >= now - BASELINE_WINDOW]
            recent = self._mean(now, 5)
            if len(base) >= 8 and recent is not None and recent < DIP_RATIO * statistics.median(base):
                return "dip"
        return "running"

    def forget(self) -> None:
        """Another step began: the previous one's figures no longer apply."""
        self.progress = self.last_point = None
        self.max_gap = 0.0
        self.last_advance = self.last_output
        self.samples.clear()
        self.spark.clear()

    def remember(self, now: float) -> dict:
        """What a later one-shot run needs to go on with the same averages."""
        p = self.progress
        points = [[t, v] for t, v in self.samples if t >= now - BASELINE_WINDOW]
        return {"output": self.last_output, "advance": self.last_advance, "gap": self.max_gap,
                "point": self.last_point and list(self.last_point), "samples": points[-MAX_POINTS:],
                "progress": p and [p.tool, p.unit, p.label, p.done, p.percent]}

    def recall(self, saved: dict) -> None:
        """Restore remember()'s output. Raises ValueError on anything else."""
        try:
            self.last_output, self.last_advance, self.max_gap = (
                _number(saved[k]) for k in ("output", "advance", "gap"))
            self.last_point = saved["point"] and tuple(map(_number, _pair(saved["point"])))
            self.samples.extend(tuple(map(_number, _pair(x))) for x in saved["samples"][-MAX_POINTS:])
            if saved["progress"]:
                tool, unit, label, done, percent = saved["progress"]
                if not all(isinstance(x, str) and len(x) < 500 for x in (tool, unit, label)):
                    raise ValueError
                self.progress = Progress(tool=tool, unit=unit, label=label,
                                         done=None if done is None else _number(done),
                                         percent=None if percent is None else _number(percent))
        except (KeyError, TypeError, ValueError):
            raise ValueError("bad history") from None

    def live(self, now: float) -> bool:
        return (not self.over and self.state(now) not in ("done", "failed", "killed", "complete")
                and now - self.last_output < ABANDONED)

    def rank(self, now: float):
        live = self.live(now)
        return (live and self.progress is not None, live, self.last_output)

    def snapshot(self, now: float) -> dict:
        p, state = self.progress, self.state(now)
        out = {
            "id": self.path.stem[:60], "state": state, "exit_code": self.end[1] if self.end else None,
            "idle": max(0.0, now - (self.last_advance if p else self.last_output)),
            "tool": None, "label": "", "pct": None, "done": None, "total": None,
            "unit": None, "speed": None, "eta": None, "spark": list(self.spark), "install": self.install.view(),
        }
        if p:
            speed = self._mean(now, AVG_WINDOW)
            eta = None
            if state == "running" and speed and p.done is not None and p.total:
                eta = max(0.0, p.total - p.done) / speed
            out.update(tool=p.tool, label=p.label, pct=100.0 if state == "done" else p.pct(),
                       done=p.done, total=p.total, unit=p.unit, speed=speed, eta=eta)
        return out


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError
    return value


def _pair(value) -> list:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError
    return value
