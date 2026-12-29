# What it shows, and how

- **Progress** from aria2c, curl, wget, ffmpeg and tqdm, which covers many Whisper and
  Hugging Face bars. Other commands show as running, without a percentage.
- **Time left** from the average speed over the last 30 seconds.
- **Slower than usual** when speed falls below 35% of its two-minute median. The estimate
  is hidden until speed settles.
- **No progress** when nothing has moved for 20 seconds, or longer for tools that report
  rarely.
- **Finished, failed or stopped** from the pipeline, or from the `[exited with code N]` or
  `[killed]` line that Claude Code usually adds to logs. Those lines are undocumented and
  sometimes missing, so a log that reaches 100% and goes quiet is shown as "100% reached".

In Chrome and Edge, "Mini window" opens a small window that stays on top.

## Installs

pip, npm and uv say little away from a terminal, so claude-task-eta reads what they leave behind,
without changing the command: the lines they print, the size of the file that pip is writing in the
temp folder, and npm's own debug log. The strip shows the package, percentage, size, speed and time
left; "Details" lists the files.
