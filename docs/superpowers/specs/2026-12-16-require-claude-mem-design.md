# Require claude-mem

## Intent
Everyone using `usage-saver` should have claude-mem. If it's missing, install it and tell them.

## Goals and limits
- Missing: add the marketplace and install, at user scope, then warn.
- Installed but disabled: warn only. Never override that choice.
- Installed and enabled: silent.
- `usage-saver` works in every case, and a session always starts.
- Python stdlib only.

## Approaches
1. `dependencies` in `plugin.json`: auto-installs at install time, but `usage-saver` stops loading without claude-mem,
   so it can't show its own warning.
2. **SessionStart check (chosen):** installs and warns, and `usage-saver` keeps working.

## Design
New `hooks/ensure_claude_mem.py`, a SessionStart hook that runs on startup only (not `/clear`, resume or compaction):

1. `claude plugin list --json`, and look for an id starting `claude-mem@`.
2. If there is none: `claude plugin install claude-mem --marketplace thedotmack/claude-mem --scope user`.
3. Show the result to the user with `systemMessage`:
   - installed: "claude-mem was missing, so I installed it. Restart Claude Code to activate it."
   - failed: the reason, and the command to run by hand.
   - disabled: "claude-mem is disabled", and `claude plugin enable claude-mem@thedotmack`.

README: say that the plugin installs claude-mem, and that claude-mem records sessions and makes its own model calls,
which count against usage. Bump the version to 0.3.0.

Tests (`tests/test_hooks.py`, with a fake `claude` CLI): missing, install failed, disabled, present, list failed.

## My calls
- The session start waits while installing (once), capped by the hook timeout.
- A failed install is retried, and warned about, at every session start until it succeeds.
- If `claude` isn't found or the list can't be read, do nothing: never install on a guess.
- Uninstalling claude-mem brings it back at the next session, because it is required.
