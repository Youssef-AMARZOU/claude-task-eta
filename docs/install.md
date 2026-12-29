# Other ways to install

The [README](../README.md) shows the usual way. The plugin holds everything it needs, except Python.
Installing it from GitHub also takes Git.

## In a terminal session

Use `/plugin marketplace add Youssef-AMARZOU/claude-task-eta`, then
`/plugin install task-eta-strip@claude-task-eta`. Run `/reload-plugins` in a session that was
already open. You can also add a folder that holds your copy of the repository. Keep that folder:
the plugin may be read from there.

## In cloud sessions

Run `python scripts/package-plugin.py OUTPUT_FOLDER`. It makes `task-eta-strip.plugin`, which you save
to your claude.ai account. New sessions then load it, in the cloud and on your computer.

## Without installing

Run `claude --plugin-dir ./plugin`, or set `CLAUDE_CODE_PLUGIN_DIRS` to the full path of the `plugin`
folder.

## The command on its own

The floating bar, terminal view, web page, `run` and API need the `claude-task-eta` command. From a copy
of this repository, use either one:

```
uv tool install .
pipx install .
```

On Windows, `scripts\install-tool.ps1` does it too. Close any running viewer before you reinstall or
upgrade, or the install fails with `os error 5` (access denied).

Without the plugin, two additions are optional: copy `plugin/skills/claude-task-eta` into
`~/.claude/skills/`, and merge `hooks/settings.example.json` into `~/.claude/settings.json` to link logs
to steps automatically. That hook relies on `tool_response.backgroundOutputPath`, which Claude Code
does not document. Do not add them along with the plugin, which already does both.
