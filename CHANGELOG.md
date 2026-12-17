# Changelog

## 0.6.1 - 2026-12-17

- The Advisor tab says when the built-in advisor was turned off and not used since. Turning it off outside a running
  session leaves no record, so it is not reported.

## 0.6.0 - 2026-12-17

- New `usage-saver:advisor` subagent: an Opus second opinion that reads a digest of the session (about 15K tokens at
  most) in place of the whole conversation. Sessions not on Opus are told to use it; run `/advisor off` as well.
- It counts toward cost, but claims no routing or context-isolation savings.

## 0.5.2 - 2026-12-17

- The plugin's agents are told not to call the advisor, which re-reads the whole conversation on a costly model.
- Cost & Savings and Model Routing show advisor calls made inside subagent runs in their own column.
- The routing hook now blocks `python -m unittest` without `-q`, and catches log and test commands on later lines
  of a multi-line command. Commands quoted inside a file being written are no longer blocked.

## 0.5.1 - 2026-12-17

- The dashboard refuses requests that name an unknown host, which blocks DNS rebinding.
- A `--host` that other machines can reach now needs `--allow-remote`.
- `USAGE_SAVER_NO_ROUTING` and `USAGE_SAVER_NO_DASHBOARD` turn parts of the plugin off.

## 0.5.0 - 2026-12-17

- The plugin moved into `plugin/`, with the dashboard inside it. If you installed `launchd.sh` before, run
  `plugin/dashboard/launchd.sh install` again.

## 0.4.1 - 2026-12-16

- Session start no longer waits past the hook limit for a slow dashboard.

## 0.4.0 - 2026-12-16

- The first session after an install or update shows the dashboard's address.

## 0.3.0 - 2026-12-16

- claude-mem is installed at session start if it is missing.

## 0.2.0 - 2026-12-16

- A **Refresh prices** button reads the rates from Anthropic's pricing page.

## 0.1.1 - 2026-12-16

- The log-reading rule for `tail` no longer matches flags on later lines.

## 0.1.0 - 2026-12-16

- First release as the `usage-saver` plugin.
