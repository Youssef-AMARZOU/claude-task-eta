# Browser extension

`extension/` shows the same progress above the prompt on claude.ai, in Chrome or Edge. The tasks
are those started with `claude-task-eta run`, or announced with `init`. A chat on claude.ai runs
nothing on your computer, so the extension has nothing to show until you start such a task.

On Windows, no administrator rights needed:

```
powershell -ExecutionPolicy Bypass -File scripts\install-extension.ps1
powershell -ExecutionPolicy Bypass -File scripts\demo-live.ps1
```

This works in a browser, not in the Claude desktop app. The first command installs or updates
`claude-task-eta` if you have `uv`, copies the extension to
`%LOCALAPPDATA%\claude-task-eta\extension` and writes its token there. Then, once, open
`chrome://extensions` or `edge://extensions`, turn on Developer mode, click "Load unpacked" and
choose that folder. The second command starts a simulated download. On other systems, load
`extension/` itself after `claude-task-eta token --write-extension-file --dest extension`.

- The strip sits just above the text field. If the page changes and no field is found, it stays at
  the bottom of the window. It appears within 5 seconds of a task starting, and disappears when
  nothing runs or the server is off. A finished task stays one minute, a stopped one 10 minutes.
- Click it for steps, speed, elapsed time, the other tasks and Hide. A hidden task comes back if it
  is started again, or when you reload the page.
- Text is in English or French, following the browser. The reason of a failure is the server's own
  sentence, so it can be in the other language.
- `token.json` lets its reader see your task titles and progress. Do not share the installed
  folder. `.gitignore` excludes that file.
- The extension may run on `https://claude.ai` and read `http://127.0.0.1:8766`, nothing else. The
  token stays in its background worker: claude.ai cannot read it, nor the strip's content.
- It works only with the server on its default port.
