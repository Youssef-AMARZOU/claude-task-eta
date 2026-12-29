"""Every task on this computer for the bar: announced ones, `run`, and plain
Claude Code background tasks that nobody announced."""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
from pathlib import Path
from typing import Dict, List

from . import state
from .i18n import STRINGS, install_text
from .installs import TOOLS, slug as _slug
from .logs import MAX_AGE
from .monitor import Monitor
from .progress import Task
from .serve import ACTIVE, RECENT, hide_paths, state_view

_STATUS = {"dip": "slow", "stalled": "stalled", "killed": "stopped", "failed": "stopped",
           "done": "done", "complete": "done"}
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
# Folders that say where a project is, not what it is.
_PLACES = {"onedrive", "desktop", "bureau", "documents", "downloads", "projects", "projets", "repos", "source", "src",
           "dev", "code", "github", "home", "users", "user"}


def project_name(folder: str) -> str:
    """The last folder's name; empty for places that are not a project."""
    path = os.path.abspath(folder)
    name = re.split(r"[\\/]", path.rstrip("\\/"))[-1]
    same = os.path.normcase(path) == os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    return "" if same or name.lower() in _PLACES | {"system32", "windows", ""} else name[:60]


def project_from_log(path: Path) -> str:
    """Claude Code names a log's folder after the project's path, with every
    symbol turned into "-". Only an approximation of the name is left."""
    slug = path.parent.parent.parent.name
    home = _slug(os.path.expanduser("~"))
    if slug.lower().startswith(home.lower()):
        slug = slug[len(home):]
    parts = [p for p in slug.split("-") if p]
    while parts and (parts[0].lower() in _PLACES or len(parts[0]) == 1):
        parts.pop(0)
    return "-".join(parts)[-40:].strip("-")


# --- names given by the hook ---------------------------------------------

def _names_dir() -> Path:
    return state.state_dir() / "names"


def remember(task_id: str, title: str, folder: str, installer: str = "") -> None:
    if not _ID.fullmatch(task_id):
        return
    state._ensure_dir()
    directory = _names_dir()
    directory.mkdir(mode=0o700, exist_ok=True)
    if not state._trusted(directory):
        return
    title = " ".join(hide_paths(title).split())[:80]
    data = json.dumps({"title": title, "project": project_name(folder), "started": time.time(),
                       "installer": installer})
    fd = os.open(directory / f"{task_id}.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(data)
    for old in directory.glob("*.json"):
        with contextlib.suppress(OSError):
            if time.time() - os.lstat(old).st_mtime > MAX_AGE:
                os.unlink(old)


def recall(task_id: str) -> dict:
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        if _ID.fullmatch(task_id) and state._trusted(_names_dir()):
            raw = json.loads((_names_dir() / f"{task_id}.json").read_text("ascii"))
            return {"title": str(raw["title"])[:80], "project": str(raw["project"])[:60], "started": float(raw["started"]),
                    "installer": raw["installer"] if raw.get("installer") in TOOLS else ""}
    return {}


# --- the list ------------------------------------------------------------

class Everything:
    def __init__(self, lang: str) -> None:
        self.monitor, self.lang = Monitor(), lang
        # A bar opened from one Claude Code session still shows them all.
        self.seen: Dict[Path, float] = {}

    def __call__(self, now: float) -> List[dict]:
        for path, task in self.monitor.tasks.items():
            if not task.install.expect:
                task.install.expect = recall(path.stem).get("installer", "")
        items = state_view(self.monitor, now, self.lang)["sessions"]
        listed = {s["session_id"]: s for s in items}
        covered = set()
        for session, pipe, tasks in self.monitor.each():
            shown = self.monitor._show(pipe, tasks, now)["task"]
            covered |= {Path(p) for step in pipe["steps"] for p in step["logs"]}
            covered |= {t.path for t in tasks if t.own or shown and t.path.stem[:60] == shown["id"]}
            if session in listed:
                logs = [t.path for t in tasks if not t.own]
                listed[session]["project"] = pipe["run"]["project"] if pipe["run"] else (
                    recall(logs[0].stem).get("project") or project_from_log(logs[0]) if logs else "")
        runs = {_same(t) for t in self.monitor.tasks.values() if t.own} - {None}
        for path, task in self.monitor.tasks.items():
            if _same(task) in runs:
                continue  # Claude started `claude-task-eta run`: its log repeats the run
            if path in covered or task.ignored or task.own or not task.tail.offset and not recall(path.stem):
                continue
            item = self.plain(path, task, now)
            if task.live(now) or now - item["updated_at"] < RECENT:
                items.append(item)
        self.seen = {p: t for p, t in self.seen.items() if p in self.monitor.tasks}
        return items

    def plain(self, path: Path, task: Task, now: float) -> dict:
        """A background task that Claude started without announcing steps."""
        snap, known = task.snapshot(now), recall(path.stem)
        status = _STATUS.get(snap["state"], "running")
        started = known.get("started") or self.seen.setdefault(path, _created(path, now))
        percent = 100.0 if status == "done" else snap["pct"]
        moving = status in ("running", "slow")
        title = known.get("title") or hide_paths(snap["label"]) or snap["tool"] or (
            "Commande" if self.lang == "fr" else "Command")
        words, detail = STRINGS[self.lang], ""
        if snap["state"] == "failed":
            detail = words["run_failed"].format(c=snap["exit_code"])
        elif status == "stopped":
            detail = words["killed"]
        phase = install_text(snap, self.lang)["phase"] if snap["install"] and status in ACTIVE else ""
        return {
            "phase": phase, "session_id": "task:" + path.stem, "title": title, "status": status, "steps": [], "current_step_index": None,
            "project": known.get("project") or project_from_log(path),
            "percent": None if percent is None else round(percent, 1),
            "eta_seconds": round(snap["eta"]) if moving and snap["eta"] is not None else None,
            "speed_bps": round(snap["speed"]) if moving and snap["unit"] == "B" and snap["speed"] is not None else None,
            "elapsed_seconds": max(0, round((now if status in ACTIVE else task.last_output) - started)),
            "detail_text": detail, "updated_at": min(task.last_output, now),
        }


def _same(task: Task):
    p = task.progress
    return (p.tool, p.label, p.total) if p and p.total else None


def _created(path: Path, now: float) -> float:
    with contextlib.suppress(OSError):
        st = os.stat(path)
        return getattr(st, "st_birthtime", st.st_ctime if os.name == "nt" else now)
    return now
