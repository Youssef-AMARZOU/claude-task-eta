# task-eta-strip

Shows the progress and time left of Claude Code background tasks above the prompt. "Details"
opens a pane with every step, the speed and the elapsed time. The strip appears when a download,
transcription or render reports its progress, and goes away a minute after the end. For pip, npm and uv, it shows the package,
the percentage, the size, the speed and the time left. Any other command shows nothing.

Install it with `/plugin install task-eta-strip --marketplace Youssef-AMARZOU/claude-task-eta`.

It needs Python 3.9 or later. The `cli/` folder holds the code that reads the task logs, locally.

This plugin runs outside the Bash sandbox with your permissions. The only program it starts is
`claude-task-eta`, and it makes no network call.
