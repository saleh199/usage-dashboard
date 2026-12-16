# Privacy

The dashboard runs on your machine. It has no account and no telemetry, and it sends none of your data anywhere.

## What it reads

- Claude Code transcripts in `~/.claude/projects/`: prompts, replies, commands and tool output
- the claude-mem database (`~/.claude-mem/claude-mem.db`), read-only
- agent definitions and installed plugins' `hooks.json` files under `~/.claude/`

## What it writes

- `dashboard.log` and a small version marker in the plugin's data directory
- `~/.claude/usage-saver/pricing.json`, when you refresh prices

## Network

- By default the server listens on `127.0.0.1` only. There is no login, so anyone you give access to with `--allow-remote`, and
  any other user on the same machine, can read what it shows.
- **Refresh prices** downloads Anthropic's public pricing page. The request carries no data of yours.
- At session start the plugin installs [claude-mem](https://github.com/thedotmack/claude-mem) from GitHub if it is
  missing.

## claude-mem

claude-mem is a separate project that the plugin requires. It records your sessions and makes its own model calls, so
session content is sent to its model provider. Read its documentation for what it stores and sends.
