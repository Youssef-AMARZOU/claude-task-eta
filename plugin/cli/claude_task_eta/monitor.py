"""Join both planes: choose the session, its pipeline and the log to show."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Dict, List, Optional

from . import runs, state as states
from .logs import find_logs, is_link, session_of
from .progress import ABANDONED, Task

MAX_SAVED = 4


class Monitor:
    def __init__(self, file: Optional[Path] = None, session: Optional[str] = None, expect: str = "") -> None:
        self.file = Path(os.path.realpath(file)) if file else None
        self.fixed = states.check_session(session) if session else None
        self.bound = self.fixed
        self.expect = expect  # the installer that the command is known to start
        self.candidates: List[str] = []
        self.tasks: Dict[Path, Task] = {}
        self.pipelines: Dict[str, dict] = {}
        self.saved: Dict[str, dict] = {}

    def poll(self, now: Optional[float] = None) -> dict:
        now = time.time() if now is None else now
        if not self.file:
            self._load_states()
        self._read_logs(now)
        if self.file:
            return self._show(None, list(self.tasks.values()), now)
        self._bind(now)
        mine = [t for t in self.tasks.values() if self.bound and self._session(t.path) == self.bound]
        return self._show(self.pipelines.get(self.bound or ""), mine, now)

    def _load_states(self) -> None:
        known, self.pipelines = self.pipelines, {}
        for session in [self.fixed] if self.fixed else states.sessions():
            try:
                found = states.load(session)
            except OSError:
                found = known.get(session)  # still busy: keep the last good state
                if self.fixed and not found:
                    raise
            except states.StateError:
                if self.fixed:
                    raise
                continue  # another session's broken state must not stop this view
            if not found:
                continue
            if found["run"] and found["status"] == "running" and not runs.is_alive(session):
                # It may have ended between the two looks: read again to be sure.
                found = self._reload(session) or found
                if found["run"] and found["status"] == "running":
                    states.end_run(found, None, interrupted=True)
            self.pipelines[session] = found
            self._follow_run(known.get(session), found)

    def _reload(self, session: str) -> Optional[dict]:
        try:
            return states.load(session)
        except (OSError, states.StateError):
            return None

    def _follow_run(self, before: Optional[dict], pipe: dict) -> None:
        """One log serves every step of a run, and a rerun replaces it."""
        if not before or not pipe["run"]:
            return
        path = runs.runs_dir() / f"{pipe['session_id']}.output"
        if before["created_at"] != pipe["created_at"]:
            self.tasks.pop(path, None)
        elif pipe["status"] == "running" and states.current(before) != states.current(pipe) and path in self.tasks:
            self.tasks[path].forget()

    def _session(self, path: Path) -> str:
        if path.parent == runs.runs_dir():
            return path.stem
        for session, pipe in self.pipelines.items():
            if any(str(path) in step["logs"] for step in pipe["steps"]):
                return session
        return session_of(path)

    def _read_logs(self, now: float) -> None:
        if self.file:
            paths = {self.file}
        else:
            paths = set(find_logs(self.fixed))
            for session, pipe in self.pipelines.items():
                own = runs.log_path(session) if pipe["run"] else None
                if own:
                    paths.add(own)
                for step in pipe["steps"]:
                    paths.update(p for p in map(Path, step["logs"]) if _readable(p))
        for gone in set(self.tasks) - paths:
            del self.tasks[gone]
        for path in paths:
            if path not in self.tasks:
                self.tasks[path] = Task(path, own=path.parent == runs.runs_dir())
                if path.stem in self.saved:
                    self.tasks[path].recall(self.saved.pop(path.stem))
            task = self.tasks[path]
            if self.expect and not task.progress:
                task.install.expect = self.expect
            if task.own:
                task.over = self.pipelines[path.stem]["status"] != "running"
            if task.ignored:
                continue
            try:
                task.poll(now)
            except OSError:
                if not self.file:
                    del self.tasks[path]

    def each(self):
        """(session, pipeline, its tasks) for every pipeline. Call poll() first."""
        for session, pipe in self.pipelines.items():
            logs = {p for step in pipe["steps"] for p in step["logs"]}
            # A finished pipeline says nothing about later work.
            yield session, pipe, [t for p, t in self.tasks.items() if not t.ignored
                                  and self._session(p) == session
                                  and (pipe["run"] or pipe["status"] == "running" or str(p) in logs)]

    def busy(self, now: float) -> bool:
        """Whether anything in view may still change without a new command."""
        if any(t.live(now) for t in self.tasks.values()
               if not t.ignored and (self.file or self._session(t.path) == self.bound)):
            return True
        pipe = self.pipelines.get(self.bound or "")
        return bool(pipe and pipe["status"] == "running" and (pipe["run"] or now - pipe["updated_at"] < ABANDONED))

    def live(self, now: float) -> List[str]:
        """Ids of the bound session's logs whose command still runs."""
        return sorted(t.path.stem for t in self.tasks.values()
                      if not t.ignored and t.live(now) and self._session(t.path) == self.bound)

    def history(self, now: float) -> dict:
        """Recent samples of the live tasks, for the next one-shot run."""
        live = sorted((t for t in self.tasks.values() if not t.ignored and t.progress and t.live(now)),
                      key=lambda t: t.rank(now))
        return {t.path.stem: t.remember(now) for t in live[-MAX_SAVED:]}

    def recall(self, saved) -> None:
        if not isinstance(saved, dict) or len(saved) > MAX_SAVED or not all(
                isinstance(v, dict) for v in saved.values()):
            raise ValueError("bad history")
        self.saved = dict(saved)

    def _active(self, now: float) -> List[str]:
        """Sessions with a pipeline under way or a log showing live progress."""
        found = {self._session(t.path) for t in self.tasks.values()
                 if not t.ignored and t.progress and t.live(now)}
        for session, pipe in self.pipelines.items():
            if pipe["status"] == "running":
                working = any(t.live(now) for p, t in self.tasks.items()
                              if self._session(p) == session and not t.ignored)
                if working or pipe["run"] or now - pipe["updated_at"] < ABANDONED:
                    found.add(session)
        return sorted(found)

    def _bind(self, now: float) -> None:
        """Follow one session, and never guess between two active ones."""
        if self.fixed:
            return
        active = self._active(now)
        self.candidates = []
        if self.bound in active:
            return
        if len(active) == 1:
            self.bound = active[0]
        elif active and not self.bound:
            self.candidates = active
        elif not active and not self.bound:
            recent = [t for t in self.tasks.values() if not t.ignored]
            if recent:
                best = max(recent, key=lambda t: (t.progress is not None, t.last_output))
                # Nothing is running: show the latest result.
                self.bound = self._session(best.path)

    def _show(self, pipe: Optional[dict], tasks: List[Task], now: float) -> dict:
        tasks = [t for t in tasks if not t.ignored and (t.tail.offset or t.install.phase)]
        if pipe:
            attached = {p for step in pipe["steps"] for p in step["logs"]}
            if pipe["status"] != "running" and any(
                    t.live(now) and t.progress and str(t.path) not in attached for t in tasks):
                pipe = None  # a finished pipeline says nothing about later work
        if pipe:
            number = states.current(pipe)
            logs = pipe["steps"][number - 1]["logs"] if number else []
            if pipe["status"] != "running":
                logs = [p for step in pipe["steps"] for p in step["logs"]][-1:]
            chosen = [t for t in tasks if str(t.path) in logs]
            if pipe["run"]:
                chosen = [t for t in tasks if t.own] or chosen
            if not chosen and pipe["status"] == "running":
                # Nothing attached yet: use what ran since the pipeline last changed.
                chosen = [t for t in tasks if str(t.path) not in attached
                          and (t.live(now) or t.last_output >= pipe["updated_at"])]
        else:
            chosen = tasks
        main = max(chosen, key=lambda t: t.rank(now)) if chosen else None
        others = [t for t in tasks if t is not main and t.progress and t.live(now)]
        return {
            "now": now,
            "session": self.bound,
            "candidates": self.candidates,
            "task": main.snapshot(now) if main else None,
            "others": [t.snapshot(now) for t in others[:6]],
            "pipeline": pipe and {
                "title": pipe["title"], "status": pipe["status"], "message": pipe["message"], "run": pipe["run"],
                "elapsed": max(0.0, (now if pipe["status"] == "running" else pipe["updated_at"]) - pipe["created_at"]),
                "steps": [{"label": s["label"], "status": s["status"]} for s in pipe["steps"]],
            },
        }


def _readable(path: Path) -> bool:
    try:
        return path.suffix == ".output" and path.parent.name == "tasks" and not is_link(path)
    except OSError:
        return False
