# Limits

- Tested on Linux by the test suite and with real installs. On Windows, seen working: the strip in
  the Claude desktop app, in a local and in a cloud session, following a pip install; and the
  floating bar, though not its pill, its list of projects or `autobar`. macOS is supported by design but
  not tested.
- npm installs were also seen working on Windows. uv installs were followed on Linux only: on Windows, the
  strip showed nothing in our test, for a reason not yet known.
- The log location is internal to Claude Code (checked with 2.1.358). Use `--file` if a log
  is not found.
- ffmpeg percentages use the longest input, so they are wrong for trimmed output.
- On Windows, Claude Code may fail to delete a log at the instant claude-task-eta reads it.
  Logs are only opened when their size or write time changes, so finished logs are left alone.
- The plugin shows nothing for a command that reports no progress, unless it is a pip, npm or uv
  install or Claude announced steps.
- pip: the percentage and time left are those of the file being downloaded, since pip does not say
  what comes next. If its output is hidden (`-q`, `| tail`), only the size received and the speed are known.
- uv with its output hidden: only the size unpacked and the number of finished downloads are known.
- npm: the percentage counts packages, not bytes. uv says when a file is over, not how far it is.
- Without the plugin's streaming process, it falls back to one read-only call every 2 seconds.
- Not yet checked on Windows: `run`, above all Ctrl+C and stopping the programs a command
  started; whether a console window flashes when the hidden server starts, and whether that server
  outlives the terminal; the plugin's "Details"
  pane, and whether its process ends on exit,
  window close and reload; refusal of symlinks and junctions; the web page's mini window,
  notifications and sound; Claude Code deleting a log while it is being read.
- The floating bar was checked on Linux only: on Windows, not yet checked are that it stays on top,
  never takes the keyboard from the app underneath, and looks right on scaled or multiple screens.
- The extension was checked in Chromium on imitations of claude.ai, not yet on the real site, nor
  in Chrome or Edge themselves.
- Commands that redirect or silence their output cannot be followed.
