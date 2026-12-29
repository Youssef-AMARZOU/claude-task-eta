# Commands

| Command | Effect |
| :--- | :--- |
| `claude-task-eta [--tui]` | Terminal dashboard |
| `claude-task-eta --web [--port 8765] [--no-open]` | Browser dashboard, until Ctrl+C |
| `claude-task-eta --json` | Current view, once |
| `claude-task-eta --json --watch` | One line a second, until nothing is running (used by the plugin) |
| `claude-task-eta --json --history` | One view, using recent samples read from stdin (the plugin's fallback) |
| `claude-task-eta run --title T [--steps "A\|B"] [--session ID] [--bar] [--no-serve] [--lang en\|fr] -- command args...` | Run a command and track it |
| `claude-task-eta bar [--lang en\|fr]` | Open the floating bar, or bring it back |
| `claude-task-eta serve [--port 8766] [--idle-exit S]` | JSON API for a browser extension |
| `claude-task-eta token --show` | Print the API token |
| `claude-task-eta token --write-extension-file --dest PATH [--port N]` | Write `token.json` |
| `claude-task-eta --ensure-serve` | Start a hidden API server unless one is running |
| `claude-task-eta init --title T --steps "A\|B\|C"` | Create or replace the session's pipeline |
| `claude-task-eta step N [--label L]` | Start step N and mark the running step done |
| `claude-task-eta attach --file PATH [--step N]` | Link a log, to the running step by default |
| `claude-task-eta done [--message M]` | Mark the pipeline finished |
| `claude-task-eta fail [--message M]` | Mark the pipeline and its running step failed |

Steps are numbered from 1. Every command accepts `--session ID`, which defaults to
`CLAUDE_CODE_SESSION_ID`. Viewers also accept `--file PATH` and `--lang en|fr`.

| Exit code | Meaning |
| :--- | :--- |
| 0 | Success |
| 1 | File or port error |
| 2 | Invalid arguments, including a step number out of range |
| 3 | Session missing, or several are active: pass `--session` |
| 4 | State missing, corrupt or from a newer version |

## Language

Everything is in English. For French, use `--lang fr`, or set `CLAUDE_TASK_ETA_LANG=fr` in the
environment, which also applies to the plugin. The browser extension follows the browser.
