# Ship the usage-saving setup as a Claude Code plugin

## Context
You want your team to get the savings you have: cheap subagents, a Bash hook that routes noisy commands to them,
routing rules, and the dashboard that shows whether it works. Today these are spread over `~/.claude` and this repo.

**Decided by you:** for your team, not the public; macOS and Linux; one plugin with everything.

## Design

**Goals:** one install gives teammates routing and the dashboard, with no hand-copied files.
**Non-goals:** Windows, public release, configurable routing rules.
**Anti-goals:** the hook blocking its own target agents; a slow or failing session start; your machine running
everything twice.

**Approaches considered:** (a) two plugins, core plus optional dashboard: recommended, but more packaging;
(b) core only: smallest, but teammates can't see their savings; (c) **one plugin, chosen**: simplest install,
and everyone runs the dashboard server.

**Plugin limits (from current docs):** a plugin can't ship CLAUDE.md, so rules are added by a SessionStart hook.
It can't set `model` / `advisorModel`, so each project puts them in `.claude/settings.json`. Its agents are named
`<plugin>:<agent>`.

**My calls, change any:** plugin name `usage-saver`, marketplace `usage-tools`; this repo becomes the plugin;
port stays 8765, overridable with `USAGE_SAVER_PORT`.

## Steps

### 0. Prerequisites
- Commit the existing uncommitted work (cache token counts: `README.md`, `collectors/cost_savings.py`,
  `public/tabs/cost_savings.js`, `tests/test_cost.py`) on its own, after tests and `diff-reviewer`.
- Work on a branch. Save this design to `docs/superpowers/specs/2026-12-16-usage-saver-plugin-design.md`.

### 1. Check what hooks really receive
With a throwaway plugin in the scratchpad, log the `agent_type` that PreToolUse gets for a plugin subagent, and
the `agentType` written to `meta.json`. The docs don't confirm either. Adjust steps 2 and 4 if it isn't
`usage-saver:<name>`.

### 2. Plugin files (repo root)
- `.claude-plugin/plugin.json` (with `version`, bumped on each release) and `marketplace.json` (source `./`).
- `agents/`: the four from `~/.claude/agents/`. In `log-triager.md`, label the macOS and Linux rows as such.
- `hooks/hooks.json`: exec form, `python3` + `${CLAUDE_PLUGIN_ROOT}`.
- `hooks/route_noisy_bash.py`: from your hook. Exempt on the part of `agent_type` after the last `:`; block
  messages name `usage-saver:test-runner` / `usage-saver:log-triager`.
- `hooks/session_rules.py` + `hooks/rules.md`: your routing rules as `additionalContext`, using the prefixed
  names. The advisor rule reads "if you have an advisor tool".

### 3. Dashboard auto-start: `hooks/ensure_dashboard.py` (SessionStart)
- Probe `/api/health` with a short timeout. If it answers, leave it alone.
- Otherwise start `server.py` detached, logging to `${CLAUDE_PLUGIN_DATA}/dashboard.log`. Never print, block or
  fail the session.
- A pidfile in the data dir records pid and plugin root. After a plugin update, stop the old server only if the
  pid reported by `/api/health` matches the pidfile, then start the new one.
- If something else holds the port, note it in the log and do nothing.
- `server.py`: add `pid` to `/api/health`; `--port` defaults to `USAGE_SAVER_PORT` or 8765.

### 4. Dashboard handles prefixed names
- `collectors/transcript_index.py:52`: `ROUTED_TO_RE` allows `:`.
- `collectors/model_routing.py` `agent_definitions()`: also read the repo's own `agents/` (path relative to the
  module), keyed `usage-saver:<name>`. Without this the model mismatch check is silently skipped.
- `verify_routing.py`: prefixed names in `HOOK_CASES` and the interception check; `--hook` defaults to the
  repo's hook.

### 5. Tests and docs
- `tests/test_hooks.py`: your 26 hook cases as unittest, plus prefixed `agent_type` cases, the rules output
  (valid JSON, under 10,000 characters) and the start/skip logic of `ensure_dashboard.py`.
- Add prefixed-name fixtures to `tests/test_model_routing.py` and `tests/test_transcript_index.py`.
- `README.md`: install steps, `python3` requirement, and a team `.claude/settings.json` snippet
  (`extraKnownMarketplaces`, `enabledPlugins`, `model: sonnet`, `advisorModel: opus`). Each teammate also runs
  `claude plugin install usage-saver@usage-tools --scope project`; updates are manual.
- `CLAUDE.md`: note the plugin layout and that auto-start replaces the LaunchAgent. `launchd.sh` stays, optional.

### 6. Switch your machine over (approving this plan covers these)
Only after step 7's local checks pass; back up each file first.
1. `~/.claude/settings.json`: remove only the `route-noisy-bash.py` hook entry. The iTerm hooks stay.
2. Remove `~/.claude/agents/{code-explorer,log-triager,test-runner,diff-reviewer}.md`.
3. `~/.claude/CLAUDE.md`: remove the "Subagent Routing" and "Advisor" sections.
4. `./launchd.sh uninstall`, so the plugin's server owns port 8765.

## Verification
1. `claude plugin validate`, then the full suite via `test-runner`.
2. Install from the local marketplace. In a new session: the server is up, the rules appear once, and a blocked
   `pytest` gets delegated to `usage-saver:test-runner`, which can run it.
3. `python3 verify_routing.py --session <id>` on a session that used all four agents.
4. Model Routing and Tools & Hooks tabs show the prefixed agents with no mismatch and no unrouted blocks.
5. Linux: run the suite and a server start in a container, if Docker is available; otherwise report it untested.
6. `diff-reviewer` before committing.

## Still needed from you
The repo has no git remote. I'll build and test against a local marketplace; before any push I'll ask where the
private repo should live (GitHub or elsewhere).
