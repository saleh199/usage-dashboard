# Out-of-box install

## Intent
Installing `usage-saver` should be enough: a teammate gets the agents, hooks, dashboard and claude-mem, and is told
where the dashboard is, without editing any settings.

## Today
A real install into an empty `CLAUDE_CONFIG_DIR` (from GitHub) installed 0.3.0, and running `ensure_claude_mem.py`
there installed claude-mem 17.11.0. Not tested: a signed-in session, the dashboard launch, claude-mem's own first
run, a second machine. The gaps: the dashboard starts silently, and the README doesn't put the requirements up front.

## Changes
1. `hooks/ensure_dashboard.py` shows `usage-saver: dashboard at http://127.0.0.1:<port>/` as a `systemMessage`, once
   per installed plugin version (a marker in `CLAUDE_PLUGIN_DATA`). Nothing is shown, and nothing is marked, when the
   dashboard isn't serving the port. It still never fails a session.
2. README install section states first: `python3` 3.9+ is required, and restart once after the first session so
   claude-mem loads.
3. Release as 0.4.0.

## Non-goals
Changing models or personal settings; replacing the two install commands; changing the claude-mem check.

## Approaches
- **Announce once per version (picked):** tells the user after install or update, then stays quiet.
- Announce at every startup: simpler, but repeats a line nobody needs after the first time.
- README only: no code, but the user still isn't told when the dashboard starts.

## Left to the builder
Marker file name, and how to confirm a just-started server is listening within the hook's 15 s timeout.
