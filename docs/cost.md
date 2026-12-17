# Cost & savings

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
| Context isolation (est.) | per subagent run (except `usage-saver:advisor`, which, like the built-in advisor, claims no routing or isolation savings): (tool-result chars ÷ 4 + output tokens) × (one cache write + one cache read for each later main-thread call until the next compaction), at main-model rates. This is an estimate of what the work would have cost had it been done in the main context. |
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
