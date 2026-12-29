"""Opt-in hook. After a tool call (PostToolUse): attach a background command's log to the running step.

Silent and fail-open: whatever happens it prints nothing and exits 0. Without a
pipeline for the session it only notes the task's name and project for the bar.
With --bar, it also opens the floating bar. Before a call (PreToolUse, in the
background), it opens the bar for a command that lasts: only its log tells.
"""
import sys

LASTS, PATIENCE = 5.0, 20.0  # seconds


def _wait_for_log(event) -> None:
    """A command in the foreground has a log too, deleted as soon as it ends."""
    import time

    from .logs import find_logs
    from .state import check_session
    from .tasks import recall

    if (event.get("tool_input") or {}).get("run_in_background") is True:
        return  # known by its path once started
    session, start, seen = check_session(event["session_id"]), time.time(), {}
    while time.time() - start < PATIENCE:
        now = time.time()
        logs = [p for p in find_logs(session) if p.stat().st_mtime > start - 2 and not recall(p.stem)]
        if seen and not logs:
            return  # it is over
        seen = {p: seen.get(p, now) for p in logs}
        lasting = [p for p, since in seen.items() if now - since >= LASTS]
        if lasting:
            if len(logs) == 1:  # with two at once, which is which is a guess
                _name(event, lasting[0])
            return _open_bar()
        time.sleep(0.5)


def _name(event, path) -> None:
    try:
        from .installs import tool_of
        from .tasks import remember

        given = event.get("tool_input") or {}
        # Never the command itself: it may hold a password.
        title = given.get("description") or str(given.get("command") or "").split(" ")[0]
        remember(path.stem, str(title), str(event.get("cwd") or ""), tool_of(str(given.get("command") or "")))
    except Exception:
        pass


def _open_bar() -> None:
    try:
        from . import bar

        bar.start(wait=False)
    except Exception:
        pass


def main() -> int:
    try:
        data = sys.stdin.buffer.read()
        if "--bar" in sys.argv[1:] and b'"PreToolUse"' in data:
            import json

            event = json.loads(data)
            if event.get("hook_event_name") == "PreToolUse":
                _wait_for_log(event)
            return 0
        # Most calls start no background task: leave before importing anything.
        if b'"backgroundOutputPath"' not in data:
            return 0
        import json

        event = json.loads(data)
        path = event["tool_response"]["backgroundOutputPath"]
        session = event["session_id"]
        if event.get("hook_event_name") != "PostToolUse" or not path or not isinstance(path, str):
            return 0
        from . import state
        from .logs import check_log

        path = check_log(path)
        _name(event, path)
        if "--bar" in sys.argv[1:]:
            _open_bar()
        current = state.load(session)
        if current and current["status"] == "running" and state.current(current):
            state.attach(session, path, timeout=2.0)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
