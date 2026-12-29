# Changelog

Versions are those of the command. The plugin's own version is in brackets.

## Unreleased

- The README has a prompt that lets Claude install the plugin, and says that Git is needed.

## 0.8.2 (plugin 0.5.2)

- uv is followed even when its messages are hidden or arrive late: package, size unpacked and number of
  finished downloads, read from its cache folder.

## 0.8.1 (plugin 0.5.1)

- pip, npm and uv are recognized when called as `uv.exe`, by their full path, or with options first.
- The README says that uv is not confirmed on Windows.

## 0.8.0 (plugin 0.5.0)

- The plugin holds its Python code: adding the marketplace is enough, with no separate command.
- Documentation moved to `docs/`, with a demo video.
- "1 package" instead of "1 packages".

## 0.7.2 (plugin 0.4.2)

- The strip no longer shows a bare timer for commands that report nothing.

## 0.7.1 (plugin 0.4.1)

- English by default. French with `--lang fr` or `CLAUDE_TASK_ETA_LANG=fr`.

## 0.7.0 (plugin 0.4.0)

- Install dashboard for pip, npm and uv: package, percentage, size, speed and time left.

## 0.6

- `autobar`: the floating bar opens by itself.
- Commands in the foreground are followed too, and the bar shows several projects.

## 0.5

- Floating bar, which shrinks to a pill.

## 0.4 and earlier

- Plugin strip, `run`, API server, browser extension, terminal view and web page.
