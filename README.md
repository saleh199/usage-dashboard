# Claude Code Observability & Token Dashboard

A local, zero-dependency (Python 3 stdlib only) dashboard over your Claude Code transcripts in
`~/.claude/projects/`. It polls live (every 3 s by default; 10 s to 5 min or Never from the header menu) and re-reads only appended bytes of changed files.

```
python3 server.py                 # http://127.0.0.1:8765/
python3 server.py --port 9000 --projects /path/to/projects
python3 -m unittest discover -s tests -v   # unit tests (synthetic fixtures)
python3 verify_routing.py [--session <id>] # end-to-end check of hook + subagent routing
```

Data stays on your machine: the server binds to `127.0.0.1` and only reads files.

## Install as a plugin (macOS and Linux)

This repo is also the `usage-saver` Claude Code plugin. You need `python3` 3.9 or later on `PATH`. Then run:

```
claude plugin marketplace add https://github.com/saleh199/usage-dashboard.git
claude plugin install usage-saver@usage-tools
```

Restart Claude Code once after your first session, so that claude-mem loads. No settings need editing. The first
session after an install or update shows the dashboard's address.

It adds:

- four subagents, `usage-saver:code-explorer`, `log-triager`, `test-runner` (Haiku) and `diff-reviewer` (Sonnet)
- a PreToolUse hook that sends log reading and test runs to those agents
- the routing rules, added to each session by a SessionStart hook
- this dashboard, started at session start on port 8765 (`USAGE_SAVER_PORT` changes it) if nothing is listening
- a SessionStart check that requires [claude-mem](https://github.com/thedotmack/claude-mem): if it's missing, the
  check installs it (from `thedotmack/claude-mem`, at user scope) and says so; if it's disabled, it only warns

claude-mem records your sessions and makes its own model calls, which count against your usage.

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
Updates are manual: `claude plugin marketplace update usage-tools`, then `claude plugin update usage-saver@usage-tools`.
Bump `version` in `.claude-plugin/plugin.json` for every release, or teammates keep the old copy. After an update,
the next session start replaces the running dashboard. Its log is `dashboard.log` in the plugin's data directory
under `~/.claude/plugins/data/`.

If you already have your own copies of these agents, the routing hook or the rules in `~/.claude`, remove them,
or everything runs twice.

## Tabs

| Tab | Collector | What it shows |
|---|---|---|
| Cost & Savings | `collectors/cost_savings.py` | API-equivalent cost per call, savings from prompt caching, subagent routing and context isolation (estimate), claude-mem's share of cost, cost over time, cache hit rate and cache token counts, wasted cache writes (estimate), reconciliation with Claude Code's own `costUSD` |
| Sessions | `collectors/sessions.py` | Cost per prompt (each turn's main-thread calls plus the subagents it spawned), the most expensive prompts, a session list, and a drill-down for the selected session: cost per prompt, its prompts, subagent runs, and a timeline of prompts, subagent launches, compactions and tool errors |
| Model Routing | `collectors/model_routing.py` | Tokens by model family over time, cache hit %, main vs subagent split, the model each run's agent definition asked for at launch vs the model it actually used, recent subagent runs linked to their parent session |
| Tools & Hooks | `collectors/tool_and_hooks.py` | Tool call frequency and error rate, result bloat (chars ÷ 4 ≈ tokens returned into context), PreToolUse interceptions (e.g. `route_noisy_bash.py`) and whether the named subagent was spawned within 15 min, hook latency (avg/p95/max), tool failures by kind (non-zero exit, permission denied, timeout, hook block, tool input error, not found), and repeated identical calls (same tool and same input, key order ignored, ≥3 times in one thread; a "loop" when they come back to back) |
| Context Health | `collectors/context_health.py` | Per-call context growth for any thread (main session or one subagent run), cache busts, and uncached spikes over `?spike=` (default 10k) |
| claude-mem | `collectors/claude_mem.py` | What the claude-mem plugin costs and does. Its own Haiku calls are priced from `~/.claude-mem/claude-mem.db` (`observer_model_calls`, opened read-only). The tab also shows the context it injects into your sessions (tokens, plus estimated cost including re-reads), its hooks (blocking vs async, with latency), its observations, summaries and captured prompts and tool uses, and observer health |

Shared filters in the header (`?range=1h|6h|24h|7d|30d|all&project=&model=&session=`) are applied by
the server before any collector runs, so every module gets them for free.

## Cost & savings

Every deduplicated API call is priced from **`pricing.json`**. It holds Claude API list prices (source URL and
fetch date are in the file), and the server reloads it whenever you edit it. Pricing covers each token type
separately: input, cache writes split by `usage.cache_creation.ephemeral_5m/1h_input_tokens`, cache reads and
output. It also covers the Haiku 5.5 tier above 100K prompt tokens, fast mode (`usage.speed`), the US routing
multiplier (`usage.inference_geo`) and web search ($10 per 1k). Model ids match by longest prefix.

**Refresh prices** (on the Cost & Savings tab) downloads Anthropic's pricing page and saves the rates to
`~/.claude/usage-saver/pricing.json` (`USAGE_SAVER_PRICING` overrides the path), which survives plugin updates.
The server uses that file unless the bundled `pricing.json` has a newer `_fetched` date; delete it to go back.
The request is made only when you click.

| Figure | Definition |
|---|---|
| Cost | `price(call)` summed |
| Saved by prompt caching | cost with every prompt token at the base input rate, minus actual |
| Saved by subagent routing | each subagent call priced on its session's main model (same token counts), minus actual |
| Context isolation (est.) | per subagent run: (tool-result chars ÷ 4 + output tokens) × (one cache write + one cache read for each later main-thread call until the next compaction), at main-model rates. This is an estimate of what the work would have cost had it been done in the main context. |
| claude-mem (est.) | observer calls priced from `~/.claude-mem/claude-mem.db` (exact; they replace the observer-session transcripts so nothing is counted twice, and fall back to those transcripts without the DB) + the injected-context estimate from the claude-mem tab. The injected part is already inside your sessions' cost. "Without claude-mem" subtracts both. Any savings from claude-mem recalling earlier work aren't measured, because transcripts have no counterfactual for them. |
| Cache hit rate and tokens | cache read ÷ (uncached input + cache writes + cache read), from the same calls as Cost (claude-mem observer calls included). Writes with no TTL split count as the default TTL, as in pricing. |
| Wasted cache writes (est.) | per call, cache-write tokens no later call in the same thread read before the write's TTL (5m or 1h) ran out: min(written, cache_read + cache_write − max later cache_read within the TTL). Writes whose TTL is still running are pending, not wasted, even if partly read. Cost is what those writes were billed; premium is that cost minus the same tokens at the plain input rate. Reads by other threads that share a prefix aren't seen, so this leans high. |
| Rebuilt after breaks (est.) | for each pair of consecutive same-model calls in a thread (each model has its own cache): rebuilt = min(later call's cache_write, earlier call's cache_read + cache_write − later call's cache_read). When the time between the calls is longer than the cache TTL (5m or 1h, from the earlier call's writes, else the thread's usual TTL), the rebuilt tokens cost (write rate − read rate) more than a cache hit. Rewrites inside the TTL (compaction, a changed prefix) aren't counted. Gaps are measured between response timestamps, so breaks right at a TTL boundary can land on either side. |
| 1h cache vs 5m (est.) | the same calls priced with every cache write at the 5m rate, then at the 1h rate. For a 5–60 min break the earlier context is a read under 1h and a rewrite under 5m; every other call keeps its actual read/write split and only the write rate changes. Premium = extra paid for 1h writes; avoided = rewrites the 1h TTL spared. |
| Cost per prompt (Sessions tab) | all calls made while a prompt's turn was in effect, plus every subagent run that turn spawned (`meta.toolUseId` → the parent's `Agent` call, else the last prompt before the run's first call). Exact, like Cost. |

**Signed in with a Claude subscription?** If so, these are API-equivalent figures, not your bill.
The tab detects `credential: login` and says so.

**Reconciliation.** Claude Code writes its own running cost into transcripts (`type: "cost-state"`,
cumulative per process). The tab compares it with the transcript-derived cost per thread. Small sessions match
to the cent. The difference on long sessions is side calls that leave no assistant line: compaction summaries,
"away" recaps (logged only as request ids in `subagents/model-calls/calls.jsonl.record`) and title generation.

## Transcript schema notes (verified on Claude Code 2.1.34x)

* Main thread: `~/.claude/projects/<project-slug>/<sessionId>.jsonl`.
* Subagents: `<project-slug>/<sessionId>/subagents/agent-<agentId>.jsonl`, plus
  `agent-<agentId>.meta.json` with `agentType`, `model` and `toolUseId`. If the meta file is missing, the name
  falls back to the parent's `Agent` tool_use `subagent_type`, joined through `toolUseResult.agentId`.
  `subagents/model-calls/*.record` files are internal and skipped.
* **Streaming dedup:** one API response is written as several `assistant` lines (one per content block) that
  share `message.id`, each repeating `usage`. Lines are merged by `message.id`, keeping the max of each of
  `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens` and `output_tokens`. The status bar
  shows raw lines next to deduplicated calls.
* A hook that exits 2 appears as an error `tool_result`:
  `PreToolUse:Bash hook error: ["<hook>"]: <stderr>`. The target subagent is taken from `` `name` subagent `` in stderr.
* Prompts: turn-starting `user` lines carry `origin.kind` (`human`, `task-notification` or `peer`); tool results
  and meta lines don't. Older transcripts without `origin` fall back to non-meta text that isn't a
  `<command-…>` wrapper. Titles come from `type: "ai-title"` (`aiTitle`).
* Compactions are `system` lines with `subtype: "compact_boundary"` and `compactMetadata`
  (`trigger`, `preTokens`, `postTokens`, `durationMs`).
* Hook successes are `attachment` lines with `attachment.type == "hook_success"` (with `durationMs`).

## Architecture

```
server.py                    HTTP + shared filters -> View -> collector -> JSON
collectors/
  transcript_index.py        TranscriptIndex: incremental scan, per-file byte offsets, dedup
                             View: filtered read API  -> messages() (each priced) / tool_calls() / hook_runs() /
                             injections() / reported_costs() / thread_list()
  __init__.py                auto-discovers every module with collect(view, params) -> REGISTRY
  _price_refresh.py          pricing page -> saved rates (helper, not a collector)
  _pricing.py                price(call[, model=, cache=]) from pricing.json (helper, not a collector)
  cost_savings.py, model_routing.py, tool_and_hooks.py, context_health.py, claude_mem.py   (tab order 5/10/20/30/40)
pricing.json                 per-model rates, reloaded on change
public/
  index.html                 shell: filters, tabs, polling (3 s default, selectable, or never), UI kit (tables, tiles, SVG charts, tooltips)
  tabs/<collector id>.js     one renderer per collector (optional)
tests/                       unittest suite on synthetic transcripts
verify_routing.py            E2E routing check against the live API
```

Results are cached per (module, query, index generation), so polling an unchanged index costs one `stat()` per file.

## Adding a collector + tab

1. **Collector**: create `collectors/burn_rate.py`:

   ```python
   MODULE = {"id": "burn_rate", "title": "Burn Rate", "order": 50}   # order = tab position (existing: 5-40)

   def collect(view, params):
       # view is already filtered by range/project/model/session; params = raw query string dict
       per_hour = {}
       for m in view.messages():           # deduplicated API calls with thread context
           h = int(m["ts"] // 3600 * 3600)
           per_hour[h] = per_hour.get(h, 0) + m["output_tokens"]
       limit = int(params.get("limit", 200_000))
       return {"points": [{"t": t, "output": v} for t, v in sorted(per_hour.items())],
               "over_limit": [t for t, v in per_hour.items() if v > limit]}
   ```

   Restart the server. The module now serves `/api/m/burn_rate` and gets a tab, drawn by the generic renderer
   (scalars become tiles, lists of objects become tables).

2. **Custom tab (optional)**: create `public/tabs/burn_rate.js` (no restart needed, just reload the page):

   ```js
   registerTab('burn_rate', {
     params: () => ({ limit: 150000 }),          // extra query params for this module
     render: (d, UI) => [
       UI.tiles([['Hours over limit', d.over_limit.length]]),
       UI.card('Output tokens per hour', null,
         UI.stacked(d.points, [['output', 'Output', 'var(--series-1)']])),
     ],
   });
   ```

   UI kit: `UI.tiles`, `UI.card(title, sub, body, 'w4'|'w6'|'w8')`, `UI.table(rows, cols, {onRow, selected})`,
   `UI.stacked`, `UI.hbars`, `UI.lines`, `UI.legend`, `UI.badge`, `UI.fmt`, `UI.pct`, `UI.time`, `UI.rerender()`.
   Colors are CSS variables (`--series-1..8` in a fixed order, plus `--good/--warning/--serious/--critical`)
   with separate dark and light values.

3. **Need a new raw field?** Add it in `FileState._assistant/_user/feed` (`transcript_index.py`) and expose it
   through a `View` method, so every collector reads the same normalized events.

Ideas that fit this shape: MCP/plugin baseline bloat (first-call `cache_creation` per session vs. enabled plugins),
hook latency budgets (`hook_runs()`), burn-rate alerts, and tool error-rate trends.

### claude-mem notes

* **Observer cost:** claude-mem's own model calls are priced exactly from the database, which records full token
  usage per call. Most of those calls never appear in `~/.claude/projects`. The few observer sessions that do
  appear as transcripts (under `~/.claude-mem/observer-sessions`) are also counted in the other tabs.
* **Hooks:** hooks are attributed to plugins by reading each installed plugin's `hooks/hooks.json`
  (`command` + `args`, plus the `async` flag). Only blocking hooks count toward "blocking hook time".
* **Injected context:** a `hook_additional_context` text item counts as claude-mem's if its text matches
  claude-mem's markers. Superpowers' SessionStart block is excluded.

## Configuration

| Env / flag | Default | Purpose |
|---|---|---|
| `--projects` / `CLAUDE_PROJECTS_DIR` | `~/.claude/projects` | transcript root |
| `--host`, `--port` | `127.0.0.1`, `8765` | bind address |
| `USAGE_SAVER_PORT` | `8765` | dashboard port, for the server and the plugin's auto-start |
| `CLAUDE_AGENT_DIRS` | — | extra agent-definition dirs (`:`-separated), e.g. a repo's `.claude/agents` |
| `?spike=` | `10000` | uncached-token spike threshold (Context Health) |
| `CLAUDE_MEM_DB` / `CLAUDE_MEM_HOME` | `~/.claude-mem/claude-mem.db` | claude-mem database and data dir |
| `CLAUDE_PLUGINS_DIR` | `~/.claude/plugins` | where plugin `hooks.json` files are read for hook attribution |
