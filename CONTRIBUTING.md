# Contributing

Bug reports and changes are welcome. See [Develop](docs/development.md) for the folders and tests.

- Add a test for each fix. For a tool whose progress is misread, add a short sample of its output to
  `tests/fixtures`, without private names or paths.
- Keep these rules: no outgoing network call, no telemetry, read-only access to Claude's logs, no
  change to Claude Code itself, and nothing left running in the background.
- The code is MIT. Do not copy code under a license that forbids that, such as the GPL.
- Say what you have not been able to test, above all on Windows and macOS.
