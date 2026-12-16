# Tab health marks

**Intent:** see which tabs need attention without opening them.

A ✓ / ! / ✕ mark beside each tab name, following the current filters. A tab shows its worst rule; no data means no mark.

| Tab | good | watch | bad |
|---|---|---|---|
| advisor | share < 10% | 10–25% | ≥ 25%, or any failed call |
| tool_and_hooks | error rate ≤ 3% | 3–10%, or repeated calls | > 10%, or a loop |
| model_routing | cache hit ≥ 80% | 50–80% | < 50%, or a routing mismatch |
| context_health | no cache busts | busts or uncached spikes | – |
| cost_savings | wasted cache writes ≤ 20% | > 20% | – |
| claude_mem | observer healthy | – | observer failing |
| sessions | no mark | | |

**Approaches:** (A, picked) each collector computes its own status, one endpoint returns all of them, tabs reuse it, so each
threshold lives in one place. (B) the browser fetches every tab's data and judges it: much heavier, and needs every tab
script loaded.

**Constraints:** stdlib and vanilla JS only. Collectors run under `INDEX.lock`. Marks refresh every 30 s, not every poll.
Icon plus accessible label, never color alone.

**Non-goals:** new metrics, notifications, history of status.
