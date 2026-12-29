# Security and privacy

**The plugin runs with your permissions.** Like any Claude Code mod, its `$` calls run outside
the Bash sandbox, so a mod can start programs and read files as you. Read
`plugin/hooks/register.tsx` before installing it. `claude plugin validate plugin` lists what it
uses:

- `hooks:` `session.start`, `tool.call` (Bash and PowerShell, never blocked or changed),
  `ui.render` (the strip and its pane)
- `calls:` `$.process.spawn`, `$.process.run`, `$.process.hookEnv`, `$.clock.after`,
  `$.clock.every`, `$.state.get`, `$.state.set`, `$.ui.open`, `$.ui.resolve`

The only program it starts is its own copy of `claude-task-eta`, with Python, and only while a background task runs. It makes
no network call and does not read or write files itself.

- To follow installs, it also reads the size of files in `pip-unpack-*` temp folders and in uv's cache, and npm's debug
  logs (`_logs` in npm's cache). It opens neither the downloaded files nor npm's configuration.
- Claude's logs are only ever opened for reading, and Claude Code itself is not modified.
- The only files written are the API token and lock described in [API server](api.md), the output of `run`, and small state files in `/tmp/claude-task-eta-{uid}`
  (`%TEMP%\claude-task-eta` on Windows, or `CLAUDE_TASK_ETA_DIR`). They hold titles, step labels
  and log paths. You can delete the folder at any time when nothing is running.
- No outgoing network calls, no telemetry. Nothing stays in the background unless you start
  `serve` or use `--ensure-serve`. The plugin's process ends with the task, or with Claude Code.
- The web page is served on `127.0.0.1` only, refuses other Host names, has a strict
  content security policy and loads nothing external. Other users and programs on the same
  computer can open it while it runs.
- `attach` accepts only task logs inside Claude Code's temp folder and refuses links.
- Raw log lines are never shown, only parsed values such as file names and speeds.
