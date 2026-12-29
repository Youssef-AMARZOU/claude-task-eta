from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import runtime, state
from .logs import check_log
from .runtime import DEFAULT_PORT
from .state import TaskEtaError, SessionError, UsageError

MAX_HISTORY = 64 * 1024
QUIET_POLLS = 3  # a log can appear a moment after its command starts

EXIT_CODES = """exit codes:
  0 success   1 file or port error   2 invalid arguments
  3 session missing or ambiguous     4 state missing, corrupt or from a newer version"""


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        raise UsageError(message)


def build_parser() -> Parser:
    raw = argparse.RawDescriptionHelpFormatter
    p = Parser(prog="claude-task-eta", epilog=EXIT_CODES, formatter_class=raw,
               description="Live progress for Claude Code background tasks. Local, never writes to Claude's files.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--tui", action="store_true", help="terminal dashboard (default)")
    mode.add_argument("--web", action="store_true", help="browser dashboard on 127.0.0.1")
    mode.add_argument("--json", action="store_true", help="print the current view once and exit")
    p.add_argument("--watch", action="store_true",
                   help="with --json, print one line a second until nothing is running")
    p.add_argument("--expect", choices=("pip", "npm", "uv"), help=argparse.SUPPRESS)  # what the mod saw start
    p.add_argument("--history", action="store_true",
                   help="with --json, read the previous call's \"history\" on stdin and return the next one")
    p.add_argument("--file", type=Path, metavar="PATH", help="show only this log")
    p.add_argument("--port", type=int, default=8765, help="port for --web (default: 8765)")
    p.add_argument("--no-open", action="store_true", help="with --web, do not open the browser")
    p.add_argument("--lang", choices=("en", "fr"), help="default: en, or CLAUDE_TASK_ETA_LANG")
    session = {"metavar": "ID", "help": "Claude Code session (default: $CLAUDE_CODE_SESSION_ID)"}
    p.add_argument("--session", **session)
    ensure = {"action": "store_true", "help": "start the hidden API server (see serve) unless it is running"}
    p.add_argument("--ensure-serve", **ensure)

    sub = p.add_subparsers(dest="command", metavar="{init,step,attach,done,fail,run,bar,autobar,serve,token}")

    def command(name: str, text: str) -> Parser:
        c = sub.add_parser(name, help=text, description=text, epilog=EXIT_CODES, formatter_class=raw)
        if name not in ("run", "bar", "autobar", "serve", "token"):
            c.add_argument("--session", default=argparse.SUPPRESS, **session)
        if name in ("init", "step", "attach"):
            c.add_argument("--ensure-serve", default=argparse.SUPPRESS, **ensure)
        return c

    c = command("init", "create or replace this session's pipeline")
    c.add_argument("--title", required=True)
    c.add_argument("--steps", required=True, metavar='"A|B|C"', help='labels separated by "|"; the first is step 1')
    c = command("step", "start a step; steps are numbered from 1, in the order given to init")
    c.add_argument("number", type=int, metavar="N", help="step number, starting at 1")
    c.add_argument("--label", help="replace the step's label")
    c = command("attach", "link a background task's log to a step")
    c.add_argument("--file", dest="log", required=True, metavar="PATH", help="the task's *.output file")
    c.add_argument("--step", type=int, metavar="N", help="step number, starting at 1 (default: the running step)")
    c = command("done", "mark the pipeline finished")
    c.add_argument("--message", default="")
    c = command("fail", "mark the pipeline and its running step failed")
    c.add_argument("--message", default="")
    c = command("run", "run a command, show its output and track it: run --title T -- command args...")
    c.usage = "%(prog)s --title TITLE [--steps \"A|B|C\"] [--session ID] [--bar] [--no-serve] -- command args..."
    c.add_argument("--title", required=True)
    c.add_argument("--steps", metavar='"A|B|C"', help="default: one step named after the title. The command can "
                   "run `claude-task-eta step N` to move on")
    c.add_argument("--session", metavar="ID", help="default: a new one. Letters, digits, - and _")
    c.add_argument("--bar", action="store_true", help="also open the floating bar")
    c.add_argument("--no-serve", action="store_true", help="do not start the hidden API server")
    c.add_argument("--lang", choices=("en", "fr"), default=argparse.SUPPRESS,
                   help="language of the API server or bar, if this starts it")
    c = command("bar", "open a small window that stays on top and shows the tasks")
    c.add_argument("--foreground", action="store_true", help="keep it in this terminal, to see errors")
    c.add_argument("--idle-exit", type=float, default=600, metavar="SECONDS",
                   help="close after this long without an active task, with --foreground (default: 600, 0: never)")
    c.add_argument("--lang", choices=("en", "fr"), default=argparse.SUPPRESS, help="default: en, or CLAUDE_TASK_ETA_LANG")
    c = command("autobar", "let Claude Code open the bar when one of its commands lasts on this computer")
    c.add_argument("switch", choices=("on", "off", "status"),
                   help="on or off changes Claude Code's settings.json, after a backup")
    c = command("serve", "read-only JSON API on 127.0.0.1, for the browser extension")
    c.add_argument("--host", default="127.0.0.1", help="127.0.0.1 or localhost only")
    c.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"default: {DEFAULT_PORT}")
    c.add_argument("--idle-exit", type=int, default=0, metavar="SECONDS",
                   help="exit once no task has been active for this long (default: 0, never)")
    c.add_argument("--lang", choices=("en", "fr"), default=argparse.SUPPRESS, help="default: en, or CLAUDE_TASK_ETA_LANG")
    c = command("token", "show the API token, or write it for the extension")
    what = c.add_mutually_exclusive_group(required=True)
    what.add_argument("--show", action="store_true", help="print the token")
    what.add_argument("--write-extension-file", action="store_true", help="write token.json to --dest")
    c.add_argument("--dest", metavar="PATH", help="the extension's folder, or a .json file")
    c.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port to write (default: {DEFAULT_PORT})")
    return p


def check_port(port: int) -> None:
    if not 0 < port < 65536:
        raise UsageError("--port must be between 1 and 65535")


def serve(args) -> int:
    from .i18n import detect
    from .serve import run

    check_port(args.port)
    if args.idle_exit < 0:
        raise UsageError("--idle-exit must be 0 or more")
    return run(args.host, args.port, args.lang or detect(), args.idle_exit)


def token(args) -> int:
    check_port(args.port)
    if args.show:
        if args.dest:
            raise UsageError("--dest goes with --write-extension-file")
        print(runtime.get_token())
        return 0
    if not args.dest:
        raise UsageError("--write-extension-file needs --dest PATH")
    print(f"wrote {runtime.write_extension_file(args.dest, args.port)}: keep it out of any repository")
    return 0


def ensure(args) -> int:
    """After a task command a failure is only a warning: the task comes first."""
    try:
        info = runtime.ensure_serve(lang=args.lang)
    except (TaskEtaError, OSError) as exc:
        print(f"claude-task-eta: {exc}", file=sys.stderr)
        return 0 if args.command else 1
    if not args.command:
        print(f"API server ready on 127.0.0.1:{info['port']} (PID {info['pid']})")
    return 0


def control(args) -> str:
    # Inside `run`, commands act on that run.
    session = (args.session or os.environ.get("CLAUDE_TASK_ETA_SESSION")
               or os.environ.get("CLAUDE_CODE_SESSION_ID"))
    if not session:
        raise SessionError("no session: pass --session ID (CLAUDE_CODE_SESSION_ID is not set)")
    if args.command == "init":
        s = state.init(session, args.title, args.steps)
        return f"pipeline ready: {len(s['steps'])} steps, start with step 1"
    if args.command == "step":
        s = state.start_step(session, args.number, args.label)
        return f"step {args.number}/{len(s['steps'])}: {s['steps'][args.number - 1]['label']}"
    if args.command == "attach":
        path = check_log(args.log)
        s = state.attach(session, path, args.step)
        return f"attached {path.name} to step {args.step or state.current(s)}"
    state.finish(session, "done" if args.command == "done" else "failed", args.message)
    return "pipeline finished" if args.command == "done" else "pipeline failed"


def viewer(args) -> int:
    from .i18n import detect, strip, view
    from .monitor import Monitor

    if args.file and args.session:
        raise UsageError("use either --file or --session")
    if args.file and not args.file.is_file():
        raise UsageError(f"file not found: {args.file}")
    check_port(args.port)
    lang = args.lang or detect()
    session = None if args.file else args.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if (args.watch or args.history) and not args.json or args.watch and args.history:
        raise UsageError("--watch and --history need --json, and exclude each other")
    monitor = Monitor(args.file, session, args.expect or "")
    if args.watch:
        return watch(monitor, lang)
    if args.history:
        data = sys.stdin.buffer.read(MAX_HISTORY + 1)
        if len(data) > MAX_HISTORY:
            raise UsageError("the history on stdin is too large")
        try:
            monitor.recall(json.loads(data or b"{}"))
            snap = monitor.poll()
        except (ValueError, RecursionError):
            raise UsageError("the history on stdin is not valid") from None
        now = snap["now"]
        print(json.dumps({**strip(snap, lang), "busy": monitor.busy(now), "live": monitor.live(now),
                          "history": monitor.history(now)}))
        return 0
    snap = monitor.poll()
    if snap["candidates"]:
        lines = "".join(f"\n  {s}  {(monitor.pipelines.get(s) or {}).get('title', '')}".rstrip()
                        for s in snap["candidates"])
        raise SessionError(f"several sessions are active, choose one with --session ID:{lines}")
    if args.json:
        print(json.dumps(view(snap, lang), indent=2))
        return 0
    if args.web:
        from .web import run
        return run(monitor, lang, args.port, not args.no_open)
    from .tui import run
    run(monitor, lang)
    return 0


def watch(monitor, lang: str) -> int:
    """Stream the view for the mod. Ends by itself, or when its reader goes away."""
    from .i18n import strip

    quiet = 0
    while True:
        snap = monitor.poll()
        busy = monitor.busy(snap["now"])
        quiet = 0 if busy else quiet + 1
        try:
            # Written every second even if unchanged: that is how a lost reader shows.
            print(json.dumps({**strip(snap, lang), "busy": busy, "live": monitor.live(snap["now"])}), flush=True)
        except OSError:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return 0
        if quiet >= QUIET_POLLS:
            return 0
        time.sleep(1)


def main(argv=None) -> int:
    # Windows pipes often use CP1252, which cannot encode every label.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        argv = list(sys.argv[1:] if argv is None else argv)
        command = None
        if "run" in argv and "--" in argv[argv.index("run"):]:
            cut = argv.index("--", argv.index("run"))
            argv, command = argv[:cut], argv[cut + 1:]
        args = build_parser().parse_args(argv)
        if args.command == "run":
            if not command:
                raise UsageError('nothing to run: put the command after "--", as in: run --title T -- python job.py')
            from .run import run
            return run(command, args.title, args.steps, args.session, not args.no_serve, args.lang, args.bar)
        if command is not None:
            raise UsageError('"--" only goes with run')
        if args.command == "bar":
            from . import bar
            if args.foreground:
                return bar.run(args.lang, args.idle_exit)
            print(bar.start(args.lang))
            return 0
        if args.command == "autobar":
            from . import autobar
            print("autobar is " + ("on" if autobar.is_on() else "off") if args.switch == "status"
                  else autobar.turn(args.switch == "on"))
            return 0
        if args.command in ("serve", "token"):
            return serve(args) if args.command == "serve" else token(args)
        if args.command:
            print(control(args), flush=True)
        if args.ensure_serve:
            return ensure(args)
        if args.command:
            return 0
        return viewer(args)
    except TaskEtaError as exc:
        print(f"claude-task-eta: {exc}", file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"claude-task-eta: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
