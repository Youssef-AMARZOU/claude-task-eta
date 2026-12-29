# API server

`claude-task-eta serve` is a read-only JSON API on `127.0.0.1:8766`, made for the browser
extension. You do not need it for the plugin, the terminal view or the web page.

```
claude-task-eta serve
claude-task-eta token --write-extension-file --dest path/to/extension
```

`GET /v1/state` returns `schema_version` (1), `generated_at` and `sessions`: every session
announced with `init` or started with `run` that is active, or that finished in the last 10 minutes. Newest first.

| Field | Meaning |
| :--- | :--- |
| `session_id`, `title` | Which job this is |
| `status` | `running`, `slow`, `stalled`, `stopped` or `done` |
| `steps` | `label` and `state` (`pending`, `running`, `done`, `failed`) |
| `current_step_index` | Position in `steps`, from 0; null if no step is running or failed |
| `percent`, `eta_seconds` | For the current step; null when unknown |
| `speed_bps` | Average over 30 seconds, in **bytes** per second; null for other units |
| `elapsed_seconds` | Since `init` or `run` |
| `detail_text` | One line to show as it is, in the server's language |
| `updated_at` | Last change, in seconds since 1970 |

`detail_text` is in English, or in French with `serve --lang fr`.
Titles and labels stay as you wrote them. Build your own text from the other fields if you need
another language.

A failed job has the status `stopped`: its step is `failed`, and `detail_text` says why.

- Each request needs the header `Authorization: Bearer <token>`. The token is created on first use
  in `%LOCALAPPDATA%\claude-task-eta\serve-token` (`~/.local/state/claude-task-eta` elsewhere, or
  `CLAUDE_TASK_ETA_DIR`). To change it, stop the server, delete that file and write `token.json`
  again.
- Any request with an `Origin` header is refused, so web pages cannot read it, and no CORS header
  is ever sent. Only the Host names `127.0.0.1` and `localhost` with the right port are accepted.
- Paths in titles, labels and messages are replaced with `…`. A folder name with spaces can leave
  a word behind, so keep private names out of titles.
- Programs running under your account can read the token, as they can read your other files.

Only one server runs at a time. `--ensure-serve`, alone or with `init`, `step` or `attach`, starts
a hidden one if needed. That one exits after 10 minutes without an active task, even if something
still polls it. For a server you start yourself, use `--idle-exit SECONDS`.
