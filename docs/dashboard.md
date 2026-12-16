# Dashboard reference

The dashboard polls live (every 3 s by default; 10 s to 5 min or Never from the header menu) and re-reads only
appended bytes of changed files.

## Tabs

Collector paths are relative to `plugin/dashboard/`.

| Tab | Collector | What it shows |
|---|---|---|
| Cost & Savings | `collectors/cost_savings.py` | API-equivalent cost per call, savings from prompt caching, subagent routing and context isolation (estimate), claude-mem's share of cost, cost over time, cache hit rate and cache token counts, wasted cache writes (estimate), reconciliation with Claude Code's own `costUSD` |
| Sessions | `collectors/sessions.py` | Cost per prompt (each turn's main-thread calls plus the subagents it spawned), the most expensive prompts, a session list, and a drill-down for the selected session: cost per prompt, its prompts, subagent runs, and a timeline of prompts, subagent launches, compactions and tool errors |
| Model Routing | `collectors/model_routing.py` | Tokens by model family over time, cache hit %, main vs subagent split, the model each run's agent definition asked for at launch vs the model it actually used, recent subagent runs linked to their parent session |
| Tools & Hooks | `collectors/tool_and_hooks.py` | Tool call frequency and error rate, result bloat (chars ÷ 4 ≈ tokens returned into context), PreToolUse interceptions (e.g. `route_noisy_bash.py`) and whether the named subagent was spawned within 15 min, hook latency (avg/p95/max), tool failures by kind (non-zero exit, permission denied, timeout, hook block, tool input error, not found), and repeated identical calls (same tool and same input, key order ignored, ≥3 times in one thread; a "loop" when they come back to back) |
| Advisor | `collectors/advisor.py` | How often the advisor model is consulted, what it costs (total, per call, share of all cost and of each session), its input and output tokens and latency, failed or unanswered calls, and sessions where it was enabled but never called. The advice itself is encrypted in the transcript and not shown |
| Context Health | `collectors/context_health.py` | Per-call context growth for any thread (main session or one subagent run), cache busts, and uncached spikes over `?spike=` (default 10k) |
| claude-mem | `collectors/claude_mem.py` | What the claude-mem plugin costs and does. Its own Haiku calls are priced from `~/.claude-mem/claude-mem.db` (`observer_model_calls`, opened read-only). The tab also shows the context it injects into your sessions (tokens, plus estimated cost including re-reads), its hooks (blocking vs async, with latency), its observations, summaries and captured prompts and tool uses, and observer health |

Shared filters in the header (`?range=1h|6h|24h|7d|30d|all&project=&model=&session=`) are applied by
the server before any collector runs, so every module gets them for free.

## Configuration

| Env / flag | Default | Purpose |
|---|---|---|
| `--projects` / `CLAUDE_PROJECTS_DIR` | `~/.claude/projects` | transcript root |
| `--host`, `--port` | `127.0.0.1`, `8765` | bind address |
| `--allow-remote` | off | required for a `--host` other machines can reach. There is no login: anyone who can reach the port can read your transcripts. Use this machine's IP address or host name |
| `USAGE_SAVER_NO_ROUTING`, `USAGE_SAVER_NO_DASHBOARD` | unset | [turn parts of the plugin off](team-setup.md#turn-parts-off) |
| `USAGE_SAVER_PORT` | `8765` | dashboard port, for the server and the plugin's auto-start |
| `CLAUDE_AGENT_DIRS` | — | extra agent-definition dirs (`:`-separated), e.g. a repo's `.claude/agents` |
| `?spike=` | `10000` | uncached-token spike threshold (Context Health) |
| `CLAUDE_MEM_DB` / `CLAUDE_MEM_HOME` | `~/.claude-mem/claude-mem.db` | claude-mem database and data dir |
| `CLAUDE_PLUGINS_DIR` | `~/.claude/plugins` | where plugin `hooks.json` files are read for hook attribution |

## claude-mem notes

* **Observer cost:** claude-mem's own model calls are priced exactly from the database, which records full token
  usage per call. Most of those calls never appear in `~/.claude/projects`. The few observer sessions that do
  appear as transcripts (under `~/.claude-mem/observer-sessions`) are also counted in the other tabs.
* **Hooks:** hooks are attributed to plugins by reading each installed plugin's `hooks/hooks.json`
  (`command` + `args`, plus the `async` flag). Only blocking hooks count toward "blocking hook time".
* **Injected context:** a `hook_additional_context` text item counts as claude-mem's if its text matches
  claude-mem's markers. Superpowers' SessionStart block is excluded.
