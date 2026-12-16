# Development

```
python3 -m unittest discover -s tests -v   # unit tests (synthetic fixtures)
python3 plugin/dashboard/verify_routing.py [--session <id>] # end-to-end check of hook + subagent routing
```

## Architecture

The plugin is `plugin/` (manifest, `agents/`, `hooks/`, `dashboard/`); tests and docs stay at the root. The tree below
is `plugin/dashboard/`, apart from `tests/`.

```
server.py                    HTTP + shared filters -> View -> collector -> JSON
collectors/
  transcript_index.py        TranscriptIndex: incremental scan, per-file byte offsets, dedup
                             View: filtered read API  -> messages() (each priced) / tool_calls() / hook_runs() /
                             injections() / reported_costs() / thread_list()
  __init__.py                auto-discovers every module with collect(view, params) -> REGISTRY
  _price_refresh.py          pricing page -> saved rates (helper, not a collector)
  _pricing.py                price(call[, model=, cache=]) from pricing.json (helper, not a collector)
  _status.py                 tab health marks: worst tone per collector (helper, not a collector)
  cost_savings.py, sessions.py, model_routing.py, tool_and_hooks.py, advisor.py, context_health.py, claude_mem.py
                             (tab order 5/7/10/20/25/30/40)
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
