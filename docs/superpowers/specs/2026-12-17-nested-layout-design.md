# Nested layout: plugin/ with the dashboard inside it

## Intent

The repo holds two different things, the plugin (routing) and the dashboard, mixed at the root. Give each its own
directory. Teammates keep one plugin, one install command and dashboard auto-start.

Not goals: a separate dashboard install, behaviour or UI changes, rewriting old specs and plans.

## Approaches

- **Nested (chosen):** `plugin/dashboard/`. The installed copy stays self-contained.
- **Siblings, repo root stays the plugin:** needs custom component paths in `plugin.json`.
- **Two plugins:** a true split, but needs a migration and two release versions.

## Layout

```
.claude-plugin/marketplace.json   "source": "./plugin"
plugin/
  .claude-plugin/plugin.json      version 0.5.0
  agents/  hooks/
  LICENSE                         copy, so installed copies keep the MIT notice
  dashboard/                      server.py collectors/ public/ pricing.json launchd.sh verify_routing.py
tests/  docs/  README.md  CLAUDE.md  LICENSE  .github/  .claude/
```

Files move with `git mv`, so history follows.

## Code changes

- `hooks/ensure_dashboard.py`
  - Start `ROOT/dashboard/server.py`, where `ROOT` is the plugin directory.
  - `outdated()`: a running `app_dir` is either `<ver>` (0.4.1 and older) or `<ver>/dashboard`. Take the install
    directory from either shape, then apply the same checks as today. Without this, old servers are silently
    never replaced. A 0.4.1 hook meeting a newer server leaves it alone, which is what we want.
- `dashboard/server.py` and `dashboard/collectors/model_routing.py`: read `plugin.json` one level up.
- `dashboard/verify_routing.py`: `--hook` defaults to `../hooks/route_noisy_bash.py`.
- Tests, CI, the release skill, `CLAUDE.md`, `README.md` and `docs/*.md`: new paths.

## Backward compatibility with older servers

A server from any released version (0.1.0 to 0.4.1) may still hold the port after an upgrade, because it outlives
the session that started it.

- The 0.5.0 hook must stop it and start the new one. All of these report `app_dir = <ver>`, `version` and `pid` in
  `/api/health`, and run `<ver>/server.py`, so `outdated()` and `runs_server()` must keep accepting that shape.
  No shim or extra file is needed.
- A session still on an older plugin version must leave a 0.5.0 server alone.
- A server run from a git checkout is left alone, as today.
- A LaunchAgent installed from a checkout points at the root `server.py`. After pulling, run
  `plugin/dashboard/launchd.sh install` again; say so in the README.

## Verification

- New tests for both `app_dir` shapes in `outdated()`, written first, including a 0.2.0 flat server replaced by
  0.5.0 and a 0.5.0 server left alone by an older hook.
- Full suite, `bash -n`, `node --check`, `claude plugin validate`.
- `python3 plugin/dashboard/server.py --port 8799` serves every tab.
- Real upgrade: with a 0.4.1 server running from a plugin cache, install 0.5.0 from the local checkout in a
  throwaway `CLAUDE_CONFIG_DIR` and confirm the files land and the old server is replaced. The docs do not say
  what an existing install does when `source` changes, so this has to be tried.

## Release

0.5.0. Committing and pushing are asked for separately.

## Left to the builder

Order of the moves and edits, and test names.
