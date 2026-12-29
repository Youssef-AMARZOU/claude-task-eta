"""`claude-task-eta autobar on`: let Claude Code open the bar by itself.

It adds two hooks to Claude Code's own settings file and touches nothing else.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from . import runtime
from .state import TaskEtaError

COMMAND = "claude-task-eta-hook --bar"
EVENTS = {
    # A command in the foreground: watched in the background, so Claude never waits.
    "PreToolUse": {"type": "command", "command": COMMAND, "async": True},
    "PostToolUse": {"type": "command", "command": COMMAND, "timeout": 5},
}


def settings_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(os.path.abspath(base)) if base else Path.home() / ".claude") / "settings.json"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise TaskEtaError(f"{path} cannot be read, so it was left alone: {exc}") from None
    hooks = data.get("hooks", {}) if isinstance(data, dict) else None
    for event in EVENTS:
        groups = hooks.get(event, []) if isinstance(hooks, dict) else None
        if not isinstance(groups, list) or not all(
                isinstance(g, dict) and isinstance(g.get("hooks", []), list) for g in groups):
            raise TaskEtaError(f"{path} has an unexpected form, so it was left alone")
    return data


def _ours(hook) -> bool:
    return isinstance(hook, dict) and hook.get("command") == COMMAND


def is_on() -> bool:
    hooks = _read(settings_path()).get("hooks", {})
    return any(_ours(h) for event in EVENTS for g in hooks.get(event, []) for h in g.get("hooks", []))


def turn(on: bool) -> str:
    path = settings_path()
    if is_on() == on:
        return "autobar is already " + ("on" if on else "off")
    data = _read(path)
    hooks = data.setdefault("hooks", {})
    for event, hook in EVENTS.items():
        if on:
            hooks.setdefault(event, []).append({"matcher": "Bash|PowerShell", "hooks": [hook]})
            continue
        groups = []
        for group in hooks.get(event, []):
            kept = [h for h in group.get("hooks", []) if not _ours(h)]
            if kept == group.get("hooks", []):
                groups.append(group)
            elif kept:
                groups.append({**group, "hooks": kept})
        hooks[event] = groups
        if not groups:
            del hooks[event]
    if not hooks:
        del data["hooks"]
    target = Path(os.path.realpath(path))  # keep a settings file that is a link to a dotfiles folder
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.copy2(target, target.with_name(target.name + ".before-claude-task-eta"))
    tmp = runtime._temp(target.parent, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    if target.exists():
        shutil.copymode(target, tmp)
    os.replace(tmp, target)
    return (f"autobar is on: the bar opens when a Claude Code command lasts on this computer.\n"
            f"Restart Claude Code. Changed file: {path}" if on else f"autobar is off. Changed file: {path}")
