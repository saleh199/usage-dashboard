# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Local observability and cost dashboard over Claude Code transcripts (`~/.claude/projects/`). Python 3 stdlib only on
the server and vanilla JS in the browser. **No third-party dependencies, on either side.**

The repo is also the `usage-tools` marketplace (`.claude-plugin/`) for the `usage-saver` plugin in `plugin/`: its
manifest, `agents/`, `hooks/` (routing, session rules, dashboard auto-start, claude-mem install check) and
`dashboard/` (server, collectors, UI). An installed plugin is a copy of `plugin/` only. Bump `version` in
`plugin/.claude-plugin/plugin.json` for every release. Plugin agents appear as `usage-saver:<name>` in transcripts
and hook input. Tests and docs stay at the root. Below, `collectors/`, `public/`, `server.py` and `pricing.json` are
relative to `plugin/dashboard/`, and `hooks/` to `plugin/`.

## Commands

```bash
python3 plugin/dashboard/server.py         # http://127.0.0.1:8765/  (--port, --host, --projects <dir>)
python3 -m unittest discover -s tests -v   # full suite (synthetic fixtures, no real data needed)
python3 -m unittest tests.test_cost.PricingTests.test_matches_claude_code_reported_cost   # single test
python3 plugin/dashboard/verify_routing.py --session <id>   # E2E check of hook + subagent routing against the RUNNING server
```

- Use `unittest`, not `pytest`. The plugin's PreToolUse hook (`hooks/route_noisy_bash.py`) blocks bare
  `pytest`/`jest`/`go test`/`npm test`/`python -m unittest` (add `-q` to run one yourself), and its session rules route test runs to `usage-saver:test-runner`.
- **Restart the server after any Python change.** The collector registry is built once at import. The plugin's
  SessionStart hook starts an installed copy from the plugin cache, not from this checkout, and leaves any server
  it didn't start from an older version alone. To develop, stop whatever holds port 8765 and run
  `python3 plugin/dashboard/server.py` here, or use `--port`. `plugin/dashboard/launchd.sh` (macOS only, optional) keeps a checkout running
  permanently instead. `public/**` (served `no-store`) and `pricing.json` (reloaded on mtime
  change) do not need a restart, but an open browser page caches each tab's JS until it is reloaded.
- To check the UI without a browser extension, render each tab with headless Chrome (`#<module_id>` selects the tab):
  `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --window-size=1440,1600 --virtual-time-budget=8000 --screenshot=out.png "http://127.0.0.1:8765/#cost_savings"`

## Architecture

For questions about how code spans files, run `graphify query "<question>"` first when `graphify-out/graph.json` exists
(local, gitignored, not auto-refreshed: trust the source over the graph, and rebuild with `/graphify` after moving files).

Data flows one way: **transcripts → `TranscriptIndex` → filtered `View` → collector → JSON → tab renderer**.

- `collectors/transcript_index.py` is the only code that parses JSONL (one exception: `hooks/advisor_digest.py` reads
  message text for the `usage-saver:advisor` subagent, which the index does not keep). `FileState` holds one transcript file (main
  thread or one subagent run) and reads appended bytes incrementally (byte offset + head-bytes check for rewrites;
  partial trailing lines are left for the next pass; malformed lines are counted in `bad_lines`, never raised).
  `View` applies the shared filters (`range`, `project`, `model`, `session`) and exposes `messages()`,
  `tool_calls()`, `prompts()`, `compactions()`, `hook_runs()`, `injections()`, `reported_costs()` and
  `thread_list()`. Every call and tool call carries `prompt` (index into its main thread's `prompts`, -1 before
  the first one); subagents inherit the prompt that spawned them via `meta.toolUseId`. Collectors read through the
  `View` only. A new raw field goes into `FileState._dispatch/_assistant/_user` plus a `View` method.
- `View` iterates live index state lazily, so it must be consumed under `INDEX.lock`. `server.run_collector` does
  this. Keep it that way, because `ThreadingHTTPServer` serves polls concurrently with `refresh()`.
- `collectors/__init__.py` auto-discovers every module with `collect(view, params)` and an optional
  `MODULE = {"id", "title", "order"}`. Modules starting with `_` (e.g. `_pricing.py`) and `transcript_index` are
  skipped. A collector's id must match `public/tabs/<id>.js`. Without that file the UI falls back to
  `UI.generic`. Output must be JSON-serializable; sets become lists through `json.dumps(default=list)`. Results are
  cached per (module, query, index generation, 30 s window).
- `public/index.html` is the shell: filters, tab nav, polling (`state.every`, 3 s default, 0 = never), and the `UI` kit (tables, tiles, `hbars` in
  HTML, `stacked`/`lines` in SVG). Each tab leads with exactly one `UI.hero` (big figure that counts up on change, a `UI.say`
  sentence, and a `UI.spark`/`UI.sbar`/`hbars` beside it); tiles take an optional tone (`good`/`watch`/`bad`, always icon + word). SVG charts are drawn after insertion at the card's real pixel width
  (`deferred`/`drawPending`), so text is never scaled. Keep that pattern rather than fixed viewBoxes. Colors are
  CSS variables in a fixed entity→color order (`UI.FAMILY`, `--series-N`), with separate dark and light values.

## Transcript facts the code depends on (verified on Claude Code 2.1.34x)

- One API response is several `assistant` lines sharing `message.id`, each repeating `usage`. Merge by id, keeping
  the **max** of each usage field (this includes `cache_creation.ephemeral_5m/1h_input_tokens` and web-search counts).
- Subagents: `<session>/subagents/agent-<id>.jsonl` plus `agent-<id>.meta.json` (`agentType`). Other files under
  `subagents/` (e.g. `model-calls/*.record`) are internal and skipped.
- Hook block = error `tool_result` text `PreToolUse:<Tool> hook error: ["<cmd>"]: <stderr>`; the routed agent comes
  from `` `name` subagent `` in stderr. Hook timing comes from `attachment.type == "hook_success"`. Injected context
  comes from `hook_additional_context` (a list of text items, one per hook).
- `cost-state` lines are Claude Code's own cumulative cost per process (`startTime`): take the max per process.
  Long sessions reconcile ~13% above transcript-derived cost because of side calls with no assistant line
  (compaction, away recaps, titles). That gap is expected, not a bug.
- Prompts are `user` lines with `origin.kind` (human / task-notification / peer). Compactions are
  `system` lines with `subtype == "compact_boundary"`. Session titles are `ai-title` lines.
- Advisor: each call is a `server_tool_use` named `advisor` with an `advisor_tool_result` (encrypted advice) in the
  same response. Its tokens are a `usage.iterations[]` entry of type `advisor_message` with its own `model`, and they
  are **not** in the top-level usage. `FileState.advisor` prices them as separate calls that `View.messages()` yields
  with `advisor: True` (so every cost total includes them). They stay out of `fs.messages`, the context curve and
  repeat detection. `attachment.type == "advisor_tool"` marks the tool being switched on.
- With an advisor call, top-level usage **sums** the `message` legs in `usage.iterations`, so it is right for billing
  but about double the prompt size. Use `transcript_index.prompt_leg()` for context sizes and cache prefixes.
- `api-request-route.credential == "login"` means a subscription, so cost figures are API-equivalent, not a bill.

## Cost and estimates

- `collectors/_pricing.py` prices one deduplicated call from `pricing.json`, or from the file `_price_refresh.py`
  saved (`~/.claude/usage-saver/pricing.json`) when its `_fetched` is at least as new. It handles the 5m/1h TTL split
  (`default_cache_write_ttl` if missing), the Haiku 5.5 >100K-prompt tier, fast mode, `inference_geo`, web search,
  and longest-prefix model-id matching. `price(m, model=X)` and `price(m, cache=False)` are the counterfactuals
  behind the savings figures. `tests/test_cost.py` pins the exact match with a real Claude Code `costUSD`. Keep
  rates sourced from the pricing page, not memory.
- Exact figures: cost, cache savings, routing savings, cost per prompt. **Estimates** (label them as such in the UI): context
  isolation and claude-mem injected-context cost, both via `FileState.later_calls()` (re-reads until the next
  compaction); wasted cache writes (`cost_savings.cache_waste`, only same-thread reads are seen); idle-gap rebuilds and the 5m-vs-1h TTL comparison (`cost_savings.idle_gaps`); and tool-result tokens (`est_tokens`: text chars ÷ 4 + 1,600 per image, so base64 is never counted).
- `collectors/claude_mem.py` reads `~/.claude-mem/claude-mem.db` **read-only** (`mode=ro`). It is the source of truth
  for observer cost, because most observer calls never reach a transcript. Hooks are attributed to plugins by
  parsing each installed plugin's `hooks/hooks.json` (`command` + `args` joined, exactly as transcripts record it).
  Observer-session transcripts (`~/.claude-mem/observer-sessions`) are still counted in the other tabs.
