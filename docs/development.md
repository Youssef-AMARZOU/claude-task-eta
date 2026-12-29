# Develop

| Folder | Holds |
| :--- | :--- |
| `plugin/hooks` | The strip and its pane (TypeScript, a Claude Code mod) |
| `plugin/cli/claude_task_eta` | The Python code: log parsing, installs, bar, terminal, web page, API |
| `plugin/skills` | How Claude announces steps |
| `extension` | The browser extension |
| `scripts` | Packaging, and install helpers for Windows |
| `tests` | Python and extension tests. The plugin's own test sits beside its code |

```
pip install -e ".[dev]"
pytest
claude plugin validate plugin
claude plugin test plugin
node --test tests/extension/extension.test.mjs
```

`pytest` also runs the extension tests when Node.js is installed. All tests run offline. The plugin has
no icon, which `validate` reports as a warning: it matters only for a listing in the plugin directory.

The automatic tests on GitHub cover Python and the extension. The two `claude plugin` commands run on
your computer only.
