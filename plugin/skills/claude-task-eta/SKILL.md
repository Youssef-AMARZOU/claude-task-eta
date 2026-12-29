---
name: claude-task-eta
description: Use before starting any long-running background task (download, transcription, ffmpeg render, large install or build) so the user can follow its steps and time left above the prompt instead of asking for progress.
---

# Task ETA

For work expected to take more than 15 seconds, describe it to claude-task-eta with its
commands. Never write or edit its state file yourself.

Steps are numbered from 1: `step 1` is the first label given to `--steps`.

1. Before launching anything, in one normal (foreground) command:

   ```
   claude-task-eta init --title "Render reel" --steps "Download|Transcribe|Render"; claude-task-eta step 1
   ```

2. Launch the work with `run_in_background`. Leave its output alone: no redirection to a
   file or `/dev/null`, no `| tail`, no `-q`, `--silent` or `-nostats`. Use `python -u`
   for Python scripts.

3. If the result gives the path of an output file, link it to the running step:

   ```
   claude-task-eta attach --file "<path of the .output file>"
   ```

   Skip this if you loaded this skill as `task-eta-strip:claude-task-eta`: the plugin does it
   for you. Skip it too if the user has set up the claude-task-eta hook.

4. When notified that the command ended, check its result, then run one of:

   ```
   claude-task-eta step 2
   claude-task-eta done --message "out.mp4 is ready"
   claude-task-eta fail --message "ffmpeg could not read the input"
   ```

   `step 2` marks step 1 as done, so run it before launching the next command. Use
   `done` only if the work succeeded.

With the plugin, progress shows above the prompt, so say nothing about it. Without it, tell
the user once per session: "Run `claude-task-eta` in another terminal to follow progress
without using tokens." Do not start a viewer yourself unless asked, do not poll the log, and
do not paste progress lines in chat unless asked.

If the command is not found and `${CLAUDE_PLUGIN_ROOT}/cli/main.py` exists, run
`python3 -B "${CLAUDE_PLUGIN_ROOT}/cli/main.py"` in its place, with the same arguments.

If claude-task-eta is missing or reports an error, carry on with the task without it. Keep
secrets out of titles, labels and messages.
