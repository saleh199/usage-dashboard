# Tab Health Marks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A ✓ / ! / ✕ mark beside each tab name.

**Architecture:** Each collector has a pure `tones(data)` function and returns `data["tones"]` and `data["status"]` (the worst
tone). `/api/tab_status` returns every status. Tab renderers read `d.tones` instead of re-deriving thresholds.

**Tech Stack:** Python 3 stdlib, vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-16-tab-health-design.md`

## Global Constraints

- No third-party dependencies, server or browser.
- Collectors run under `INDEX.lock` (use `server.run_collector`).
- Marks refresh every 30 s, not on the 3 s poll; they follow the current filters.
- Icon plus accessible label, never color alone.
- Tests use `unittest`, run by the `test-runner` subagent.
- Commit only if the user asks; no Claude co-author trailer.

## Review Focus

- Range with no data: no mark on any tab, not a green ✓.
- Advisor call still in flight: must not turn the tab red (Task 1 test).
- One collector raising: its mark is missing, the others still show (Task 2).
- `observer-health.json` missing or not an object: no mark on claude-mem (Task 1 test).
- Paused polling or a fast filter change: a slow, older status response must not overwrite a newer one (Task 2).

---

### Task 1: Tones in the collectors

**Files:**
- Create: `collectors/_status.py`, `tests/test_status.py`
- Modify: `collectors/{advisor,tool_and_hooks,model_routing,context_health,cost_savings,claude_mem}.py`

**Interfaces:**
- Produces: `_status.stamp(data: dict, tones: dict[str, str | None]) -> dict` sets `data["tones"] = tones` and
  `data["status"]` = worst of `bad` > `watch` > `good`, or `None` if all are `None`; returns `data`.
- Produces: `tones(data: dict) -> dict` in each of the six modules (`advisor.tones(data, now=None)`); each `collect`
  ends with `return stamp(data, tones(data))`. `sessions` is unchanged.

| Module | Key | Input | Value (`None` when there is no data) |
|---|---|---|---|
| advisor | `share` | `summary.share_pct` | ≥25 bad, ≥10 watch, else good; None if `summary.calls == 0` |
| advisor | `failed` | `summary.errors + summary.stale_unanswered` | >0 bad, else None |
| tool_and_hooks | `errors` | `summary.error_pct` | >10 bad, >3 watch, else good |
| tool_and_hooks | `repeats` | `summary.loops`, `summary.repeat_waste` | loops bad, waste watch, else None |
| model_routing | `cache` | sum of `families[*]`: cache_read ÷ (input+cache_write+cache_read) | ≥80 good, ≥50 watch, else bad |
| model_routing | `mismatch` | count of `agents[*].status == "mismatch"` | >0 bad; 0 → good if any agent has calls |
| context_health | `busts` | `totals` | None if `threads == 0`; busts watch, else good |
| context_health | `spikes` | `totals.spikes` | >0 watch, else None |
| cost_savings | `waste` | `summary.calls`, `cache_waste.wasted_pct` | None if no calls; >20 watch, else good |
| claude_mem | `observer` | `installed`, `health.consecutiveFailures` | None unless installed and `health` is a dict; failures bad, else good |

`summary.stale_unanswered` is new in the advisor collector: calls with `not answered`, not `error`, and `now - ts > 600`.
The collector computes it with `time.time()`; `advisor.tones` needs no clock.

- [ ] **Step 1: Write the failing tests** in `tests/test_status.py`

```python
class StatusTests(unittest.TestCase):
    def test_worst_tone_wins(self):
        self.assertEqual(stamp({}, {"a": "good", "b": "bad", "c": "watch"})["status"], "bad")
        self.assertIsNone(stamp({}, {"a": None})["status"])

    def test_empty_range_has_no_mark(self):
        ix = TranscriptIndex(Path(tempfile.mkdtemp()), min_refresh_interval=0)
        ix.refresh(force=True)
        for mid in ("advisor", "tool_and_hooks", "model_routing", "context_health", "cost_savings"):
            self.assertIsNone(REGISTRY[mid]["collect"](View(ix), {})["status"], mid)

    def test_thresholds(self):
        adv = lambda share, failed=0: advisor.tones({"summary": {"calls": 1, "share_pct": share, "errors": failed, "stale_unanswered": 0}})
        self.assertEqual([adv(9.9)["share"], adv(10)["share"], adv(25)["share"]], ["good", "watch", "bad"])
        self.assertEqual(adv(1, failed=1)["failed"], "bad")
        err = lambda pct: tool_and_hooks.tones({"summary": {"error_pct": pct, "loops": 0, "repeat_waste": 0}})["errors"]
        self.assertEqual([err(3), err(3.1), err(10.1)], ["good", "watch", "bad"])

    def test_in_flight_advisor_call_is_not_failed(self):
        data = {"summary": {"calls": 1, "share_pct": 1, "errors": 0, "unanswered": 1, "stale_unanswered": 0}}
        self.assertIsNone(advisor.tones(data)["failed"])

    def test_missing_observer_health_has_no_mark(self):
        for health in (None, [], "x"):
            self.assertIsNone(claude_mem.tones({"installed": True, "health": health})["observer"])
```

Use the same `View` construction as the existing tests (check `tests/test_cost.py` setUp) if it differs.

- [ ] **Step 2: Run** `python3 -m unittest tests.test_status -v`. Expected: FAIL, no module `_status`.
- [ ] **Step 3: Implement** `_status.stamp` and the six `tones` functions from the table.
- [ ] **Step 4: Run** `python3 -m unittest discover -s tests -v`. Expected: all pass.

### Task 2: Endpoint and UI

**Files:**
- Modify: `server.py` (`Handler.do_GET`), `public/index.html`, the six `public/tabs/*.js` matching Task 1

**Interfaces:**
- Consumes: `data["status"]`, `data["tones"]`.
- Produces: `GET /api/tab_status?<filters>` → `{module_id: "good"|"watch"|"bad"|null}`.

- [ ] **Step 1: Endpoint.** Call `run_collector(mid, q)` for each `REGISTRY` id, each in its own `try` that prints the
  traceback and yields `null`.
- [ ] **Step 2: Nav marks.** Add `async function loadStatus()` in `public/index.html`. For each nav button, replace any
  existing `.mark` with `<span class="mark t-<tone>" role="img" aria-label=… title=…>` holding `UI.TONE[tone][0]`;
  labels are "healthy", "watch", "problem" (`UI.TONE`'s "saving" is wrong here). No element when null. Color is
  `var(--tone)`. Keep a request counter and ignore stale responses. Call it at start, from the `filterTimer` tick, on
  range change and on each filter change.
- [ ] **Step 3: One definition.** In the tab renderers, replace inline tone expressions covered by the table with
  `d.tones.<key> ?? null`: advisor hero and share tile (`share`), failed tile (`failed`); tools hero and error tile
  (`errors`), repeats tile (`repeats`); routing hero (`cache`), mismatch tile (`mismatch`); context hero (`busts`),
  bust tile (`busts`, watch only when `totals.busts`), spike tile (`spikes`); cost waste tile (`waste`, watch only).
  Flag words stay as they are. claude-mem's existing health badge stays.
- [ ] **Step 4: Verify.** `./launchd.sh restart`, then
  `curl -s 'http://127.0.0.1:8765/api/tab_status?range=7d'` → a JSON object with seven keys, `sessions` null.
  Screenshot `http://127.0.0.1:8765/#advisor` with headless Chrome (command in `CLAUDE.md`) and check the marks show
  beside the tab names.
