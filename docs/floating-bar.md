# Floating bar

`claude-task-eta bar` opens a small bar that stays on top of other windows, for use beside the
Claude desktop app or any other program. It needs no browser and does not touch the app.

```
claude-task-eta bar
claude-task-eta run --title "Get the film" --bar -- aria2c https://example.com/film.mp4
```

- Drag it anywhere: it remembers its place. Click it for steps, speed, elapsed time, the other
  tasks, Shrink and Quit. When another task has failed, the bar says so in red.
- It shows every task on this computer: those started with `run`, those announced with `init`, and
  the commands of all Claude Code sessions. A task that Claude runs in the cloud is not on
  this computer, so it cannot appear.
- With several tasks, it shows how many, the longest time left ("at least" when a task gives none)
  and one segment per task. Click it for one line per task, problems first, and a line for details.
- Shrink turns it into a small pill with the percentage, red if a task has failed. Click the pill to
  get the bar back. When nothing runs, it becomes a gray pill by itself.
- Only Quit closes it, or 10 minutes without a task. A finished task stays one minute, a stopped one
  10 minutes. `claude-task-eta bar` opens it again at any time.
- `run --bar` opens it along with a command. On Windows, `scripts\demo-live.ps1 -Bar` shows it with
  a simulated download.
- `claude-task-eta autobar on` lets Claude Code open it by itself. See below.
- It works with the mouse only. `claude-task-eta` in a terminal shows a task without one.
- It needs tkinter, which Python for Windows includes. On Linux, install `python3-tk`.

## Open it by itself

```
claude-task-eta autobar on
claude-task-eta autobar off
```

`on` adds two hooks, `PreToolUse` and `PostToolUse`, to Claude Code's `settings.json`, after a copy named
`settings.json.before-claude-task-eta`; `off` removes only those hooks. Restart Claude Code after either.
The bar then opens when any local session starts a background task, or when a command lasts more than
5 seconds. The hooks never block, change or delay a command. Limits:

- If you take more than 15 seconds to allow a command, the bar does not open for it.
- Logs of commands in the foreground are internal to Claude Code (seen on Linux with 2.1.358).
- A tool that says nothing at all about its progress shows the elapsed time only.

The hooks keep the task's description (or, without one, the program's name, never the full command)
and its folder's name in the state folder, for 12 hours.
