<div align="center">

# Claude Code Observability & Token Dashboard

**See what your Claude Code sessions cost, where the tokens go, and what saves you money.**

[![CI](https://github.com/saleh199/usage-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/saleh199/usage-dashboard/actions/workflows/ci.yml)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

[Install](#-install-as-a-plugin-macos-and-linux) · [Screenshots](#-screenshots) · [Docs](#-docs)

<img src="docs/images/cost-savings.png" alt="Cost & Savings tab: total cost, savings from caching and routing, cost by model" width="900">

</div>

The dashboard reads the transcripts in `~/.claude/projects/` and needs only Python 3. Your data stays on your machine:
the server binds to `127.0.0.1`. You can [turn parts off or uninstall](docs/team-setup.md#turn-parts-off).

## ✨ What you get

| | |
|---|---|
| 💰 **Cost & savings** | What you spent, and what prompt caching and subagent routing saved |
| 🧾 **Cost per prompt** | The most expensive prompts, with a drill-down into each session |
| 🔀 **Model routing** | Tokens by model, and main thread vs. subagents |
| 🛠️ **Tools & hooks** | Failed calls, hook blocks and latency, repeated calls |
| 🧠 **Context health** | Context growth per thread, cache busts and uncached spikes |
| 🎓 **Advisor & claude-mem** | What each of them costs you |

## 📦 Install as a plugin (macOS and Linux)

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
- an `advisor` subagent: an Opus second opinion for a cheaper main model, given a short digest of the session by a
  hook. The built-in advisor re-reads the whole conversation on every call, so turn it off with `/advisor off`
- [claude-mem](https://github.com/thedotmack/claude-mem): **installed for you if it's missing**. It records your
  sessions and makes its own model calls, which count against your usage.

If you already have your own copies of these agents, the routing hook or the rules in `~/.claude`, remove them,
or everything runs twice.

## 🚀 Run without the plugin

```
python3 plugin/dashboard/server.py                 # http://127.0.0.1:8765/
python3 plugin/dashboard/server.py --port 9000 --projects /path/to/projects
```

On macOS, `plugin/dashboard/launchd.sh install` keeps a checkout's server running. If you installed it before 0.5.0,
run it again after pulling: the server has moved.

## 📸 Screenshots

All screenshots show made-up demo data.

### Sessions: what each prompt cost

<img src="docs/images/sessions.png" alt="Sessions tab: average cost per prompt and the most expensive prompts" width="900">

### Model routing: who did the work

<img src="docs/images/model-routing.png" alt="Model Routing tab: cache hit rate, tokens over time by model, main vs subagent" width="900">

### Tools & hooks: what failed, and what got delegated

<img src="docs/images/tools-hooks.png" alt="Tools and Hooks tab: failed tool calls, hook interceptions and recent failures" width="900">

## 📚 Docs

- [Plugin details, team setup and updates](docs/team-setup.md)
- [Dashboard reference](docs/dashboard.md): tabs, filters, configuration
- [Cost & savings](docs/cost.md): how each figure is calculated, and which are estimates
- [Privacy](docs/privacy.md): what is read, written and sent
- [Changelog](CHANGELOG.md)
- [Development](docs/development.md): tests, architecture, adding a tab, transcript format
