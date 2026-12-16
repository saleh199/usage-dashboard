# Claude Code Observability & Token Dashboard

A local dashboard that shows what your Claude Code sessions cost and where the tokens go. It reads the transcripts in
`~/.claude/projects/` and needs only Python 3, with no other dependencies. Your data stays on your machine: the server
binds to `127.0.0.1`.

## Install as a plugin (macOS and Linux)

You need `python3` 3.9 or later on `PATH`.

```
claude plugin marketplace add https://github.com/saleh199/usage-dashboard.git
claude plugin install usage-saver@usage-tools
```

Restart Claude Code once after your first session. The first session after an install or update shows the dashboard's
address (by default http://127.0.0.1:8765/).

The `usage-saver` plugin adds:

- the dashboard, started at session start
- four cheaper subagents for code search, logs, tests and diff review, plus a hook and rules that send that work to them
- [claude-mem](https://github.com/thedotmack/claude-mem): **installed for you if it's missing**. It records your
  sessions and makes its own model calls, which count against your usage.

If you already have your own copies of these agents, the routing hook or the rules in `~/.claude`, remove them,
or everything runs twice.

## Run without the plugin

```
python3 server.py                 # http://127.0.0.1:8765/
python3 server.py --port 9000 --projects /path/to/projects
```

## Docs

- [Plugin details, team setup and updates](docs/team-setup.md)
- [Dashboard reference](docs/dashboard.md): tabs, filters, configuration
- [Cost & savings](docs/cost.md): how each figure is calculated, and which are estimates
- [Development](docs/development.md): tests, architecture, adding a tab, transcript format
