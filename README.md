# claude-task-eta

See what Claude Code is downloading, and how long is left, right above the prompt.

[![A pip install followed above the prompt](docs/media/demo.gif)](docs/media/demo.mp4)

[Watch the full video](docs/media/demo.mp4) (silent, with captions).

When Claude runs a long install or download, you normally see a command and a spinner. This plugin
adds a strip with the package, percentage, size, speed and time left. It works in the Claude desktop
app, for local and cloud sessions, and in the terminal.

| Tool | Percentage | Speed and time left |
| :--- | :--- | :--- |
| pip | Yes, for the current file | Yes |
| npm | Yes, in packages | No |
| uv (Linux only for now) | Yes, in finished files | No |
| aria2c, curl, wget, ffmpeg, tqdm | Yes | Yes |
| Anything else | Nothing is shown, unless Claude announces steps | |

## Install

You need [Python 3.9 or later](https://www.python.org/downloads/).

**In the Claude desktop app**

1. Click **+** next to the prompt, then **Plugins** and **Add marketplace**.
2. Enter `Youssef-AMARZOU/claude-task-eta`.
3. Click **Add plugin** and choose **task-eta-strip**.

**In a terminal**

```
claude plugin install task-eta-strip --marketplace Youssef-AMARZOU/claude-task-eta
```

**Try it.** Open a new conversation and send:

```
Create a Python virtual environment in a temporary folder and install torch in it with pip, without hiding the output.
```

The strip opens above the prompt. There is nothing to configure.

**Nothing shows?** Send a second message, since the plugin may load only then. Then check that Python
opens from a terminal, and that Claude Code is up to date: it must support mods (built with 2.1.358).

More: [cloud sessions, the separate command, trying it without installing](docs/install.md).

## Private by design

- Everything stays on your computer: no outgoing network call, no telemetry.
- It only reads Claude's logs and the size of files being downloaded. It never blocks or changes a
  command, and does not modify Claude Code.
- It runs with your permissions, outside the Bash sandbox, like any mod. Read
  [what it does exactly](docs/security.md) before installing it.

## Other views

| View | For |
| :--- | :--- |
| [Floating bar](docs/floating-bar.md) | A small window that stays on top, with every project at once |
| [Terminal and web page](docs/commands.md) | `claude-task-eta` and `claude-task-eta --web` |
| [`run`](docs/run.md) | Following any command, without Claude |
| [Browser extension](docs/browser-extension.md) | The same strip on claude.ai |
| [API](docs/api.md) | Read-only JSON for your own tools |

## Good to know

- pip's time left is for the file being downloaded, not the whole install: pip does not say what
  comes next.
- If the output is hidden (`-q`, `| tail`), only the size received and the speed are known.
- pip and npm were seen working on Windows and Linux. uv works on Linux, but showed nothing in our test on
  Windows: the install runs normally, without the strip. macOS is not supported yet.

[All limits](docs/limits.md), [How it works](docs/how-it-works.md), [Changelog](CHANGELOG.md) ·
[Contributing](CONTRIBUTING.md)

Not affiliated with Anthropic. [MIT license](LICENSE).
