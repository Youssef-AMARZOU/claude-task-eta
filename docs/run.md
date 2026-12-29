# Track any command

`run` starts a command, shows its output as usual and tracks it. Claude Code is not needed.

```
claude-task-eta run --title "Get the film" -- aria2c https://example.com/film.mp4
```

- Everything after `--` is the command. It is started directly, not through a shell, so pipes, `&&`,
  `>` and variables do nothing by themselves. To use them, run a shell: `-- cmd /c "a && b"`.
- `run` exits with the command's own exit code. Code 0 marks every step done. Any other code
  marks the current step failed, and `detail_text` gives the code.
- Ctrl+C or a termination signal stops the command and the programs it started, and marks the job
  as interrupted. A command that does not stop within a few seconds is killed. If `run` itself is
  killed (Task Manager, `kill -9`), the job is shown as interrupted, but the command may go on.
- With `--steps "Get|Render"`, the command itself moves on with `claude-task-eta step 2`. It needs
  no `--session` there.
- The hidden API server starts too. `--no-serve` prevents that.
- Progress is read from aria2c, curl, wget, ffmpeg, tqdm and pip. For other commands you see the
  state and elapsed time, without a percentage.
- The command writes to a pipe, not to a terminal, so some tools change or drop their progress bar.
  pip shows its bar only at the end, unless you add `--progress-bar raw`.
- On Windows, a `.cmd` or `.bat` command is refused if an argument contains a quote, a line break
  or any of `% & | < > ^ !`, because Windows would interpret them.

The output is also copied to `runs/` in the state folder (`%TEMP%\claude-task-eta` on Windows, or
`CLAUDE_TASK_ETA_DIR`), up to 8 MB per command: beyond that, the middle is dropped. Whatever the
command prints is in that file, secrets included. It is deleted 10 minutes after the end, by the
API server or by the next `run`. With `--no-serve`, the last one stays until then.
