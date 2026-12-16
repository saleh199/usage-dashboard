# Plugin details, team setup and updates

## What the plugin installs

The `usage-saver` plugin adds:

- four subagents, `usage-saver:code-explorer`, `log-triager`, `test-runner` (Haiku) and `diff-reviewer` (Sonnet)
- a PreToolUse hook that sends log reading and test runs to those agents
- the routing rules, added to each session by a SessionStart hook
- this dashboard, started at session start on port 8765 (`USAGE_SAVER_PORT` changes it) if nothing is listening
- a SessionStart check that requires [claude-mem](https://github.com/thedotmack/claude-mem): if it's missing, the
  check installs it (from `thedotmack/claude-mem`, at user scope) and says so; if it's disabled, it only warns

claude-mem records your sessions and makes its own model calls, which count against your usage.

## Turn parts off

Set these in the `env` block of `~/.claude/settings.json` (or a project's `.claude/settings.json`), then start a new
session (any value except `0` or empty turns the part off):

```json
{"env": {"USAGE_SAVER_NO_ROUTING": "1", "USAGE_SAVER_NO_DASHBOARD": "1"}}
```

- `USAGE_SAVER_NO_ROUTING`: no commands are blocked and the routing rules are not added. The subagents stay
  available.
- `USAGE_SAVER_NO_DASHBOARD`: sessions no longer start the dashboard. A running one is not stopped.

## Stop the dashboard and uninstall

The server keeps running after your sessions end. To stop it (use your port if you changed it):

```bash
kill $(lsof -tiTCP:8765 -sTCP:LISTEN)
claude plugin uninstall usage-saver@usage-tools
claude plugin marketplace remove usage-tools
```

If you ran `launchd.sh install`, run `launchd.sh uninstall` instead of `kill`. claude-mem is a separate plugin and
stays installed; remove it with `claude plugin uninstall claude-mem@thedotmack`.

## Team setup

To set it up for a team project, commit this to the project's `.claude/settings.json`. A plugin cannot set the
models itself. The advisor is optional and depends on your plan.

```json
{
  "extraKnownMarketplaces": {"usage-tools": {"source": {"source": "git", "url": "https://github.com/saleh199/usage-dashboard.git"}}},
  "enabledPlugins": {"usage-saver@usage-tools": true},
  "model": "sonnet",
  "advisorModel": "opus"
}
```

Each teammate still runs `claude plugin install usage-saver@usage-tools --scope project` once per clone.

## Updates

Updates are manual: `claude plugin marketplace update usage-tools`, then `claude plugin update usage-saver@usage-tools`.
Bump `version` in `plugin/.claude-plugin/plugin.json` for every release, or teammates keep the old copy. After an update,
the next session start replaces the running dashboard. Its log is `dashboard.log` in the plugin's data directory
under `~/.claude/plugins/data/`.
