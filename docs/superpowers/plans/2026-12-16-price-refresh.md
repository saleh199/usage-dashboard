# Price Refresh Button Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Refresh prices button that updates the dashboard's model rates from Anthropic's pricing page.

**Architecture:** `_pricing.table()` chooses between the bundled `pricing.json` and a saved copy outside the plugin
cache. A new helper `collectors/_price_refresh.py` downloads, parses, validates and saves. `server.py` exposes it as
one POST endpoint, and the Cost & Savings tab calls it. Prices are applied at query time, so no restart is needed.

**Tech Stack:** Python 3.9 stdlib (`urllib`, `http.server`, `unittest`), vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-16-price-refresh-design.md`

## Global Constraints

- No third-party dependencies. Must run on Python 3.9.
- Tests use no network and never read or write the real `~/.claude/usage-saver/pricing.json`.
- Source URL, hardcoded: `https://platform.claude.com/docs/en/about-claude/pricing.md`.
- Saved file: `~/.claude/usage-saver/pricing.json`; env override `USAGE_SAVER_PRICING`.
- Only `models` and `_fetched` change on refresh. No network request without a click.
- Work on branch `price-refresh`. Commits: author `saleh.saiid@gmail.com`, **no** Co-Authored-By trailer.
- Run tests with `python3 -m unittest` through `usage-saver:test-runner`.

## Review Focus

1. Offline, timeout or HTTP error: a readable message, saved file untouched (Task 3).
2. A 200 response that is not the pricing page (captive portal, redesign): rejected (Task 2).
3. Saved file is corrupt or half hand-edited: dashboard keeps working on bundled rates (Task 1).
4. First ever refresh, `~/.claude/usage-saver/` does not exist: created (Task 3).
5. Two clicks or two open browser tabs at once: one refresh runs, the other is told so (Task 3).

---

### Task 1: Choose between bundled and saved prices

**Files:**
- Modify: `collectors/_pricing.py` (`table()` and its state)
- Modify: every `tests/test_*.py` (isolation line)
- Test: `tests/test_price_refresh.py` (create)

**Interfaces — Produces:**
- `_pricing.override_path() -> Path` (reads the env var on every call)
- `_pricing.active_file() -> Path` (the file `table()` returns)
- `_pricing.table() -> dict` (unchanged signature)

- [ ] **Step 1: Branch and isolate tests**

`git switch -c price-refresh`. Add `os.environ["USAGE_SAVER_PRICING"] = os.devnull` near the top of every existing
test module (import `os` if needed).

- [ ] **Step 2: Write the failing tests**

```python
BUNDLED = _pricing.PRICING_FILE

class ActiveFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.saved = Path(tmp.name) / "usage-saver" / "pricing.json"
        p = mock.patch.dict(os.environ, {"USAGE_SAVER_PRICING": str(self.saved)}); p.start(); self.addCleanup(p.stop)

    def save(self, fetched, text=None):
        data = json.loads(BUNDLED.read_text()); data["_fetched"] = fetched
        data["models"]["claude-opus-5-5"]["output"] = 99
        self.saved.parent.mkdir(parents=True, exist_ok=True)
        self.saved.write_text(text if text is not None else json.dumps(data))

    def output_rate(self):
        return _pricing.table()["models"]["claude-opus-5-5"]["output"]

    def test_no_saved_file_uses_bundled(self):
        self.assertEqual((_pricing.active_file(), self.output_rate()), (BUNDLED, 20))

    def test_newer_saved_file_wins(self):
        self.save("2999-01-01")
        self.assertEqual((_pricing.active_file(), self.output_rate()), (self.saved, 99))

    def test_same_date_saved_file_wins(self):
        self.save(json.loads(BUNDLED.read_text())["_fetched"])
        self.assertEqual(self.output_rate(), 99)

    def test_older_saved_file_loses(self):
        self.save("2000-01-01")
        self.assertEqual(self.output_rate(), 20)

    def test_corrupt_saved_file_falls_back(self):
        for text in ("{not json", "[]", '{"_fetched": "2999-01-01"}'):
            self.save("x", text)
            self.assertEqual(self.output_rate(), 20, text)
```

- [ ] **Step 3: Run** `python3 -m unittest tests.test_price_refresh -v`. Expected: FAIL, no attribute `active_file`.

- [ ] **Step 4: Implement** in `collectors/_pricing.py`. Cache on the pair of (path, mtime_ns) for both files. A
saved file counts only if it parses to a dict with a `models` dict; it wins when its `_fetched` string is `>=` the
bundled one.

- [ ] **Step 5: Run** the full suite, `python3 -m unittest discover -s tests -v`. Expected: PASS.

- [ ] **Step 6: Commit** `collectors/_pricing.py`, `tests/`, the spec and this plan:
`git commit -m "Read a saved price file when it is as new as the bundled one"`

---

### Task 2: Parse and merge the pricing page

**Files:**
- Create: `collectors/_price_refresh.py` (leading underscore keeps it out of collector discovery)
- Create: `tests/fixtures/pricing_page.md`
- Test: `tests/test_price_refresh.py`

**Interfaces — Produces:**
- `class RefreshError(Exception)` (message is shown to the user)
- `parse(md: str) -> dict[str, dict]`: model id to rates in `pricing.json` shape
- `merge(current: dict, parsed: dict, today: str) -> tuple[dict, dict]`: new table, and
  `{"changes": [{"model", "field", "old", "new"}], "added": [model], "unlisted": [model]}`

- [ ] **Step 1: Create the fixture.** Download the source URL and keep only the `## Model pricing` section (table and
footnotes) and the `### Fast mode pricing` section (text and table), headings unchanged.

- [ ] **Step 2: Write the failing tests**

```python
PAGE = (Path(__file__).parent / "fixtures" / "pricing_page.md").read_text()

class ParseTests(unittest.TestCase):
    def test_reproduces_bundled_rates(self):
        bundled = json.loads(BUNDLED.read_text())["models"]
        parsed = pr.parse(PAGE)
        self.assertEqual(set(bundled) - set(parsed), set())
        for model, rates in bundled.items():
            self.assertEqual(parsed[model], rates, model)
        self.assertIn("claude-opus-4-1", parsed)

    def assertRejected(self, md):
        with self.assertRaises(pr.RefreshError):
            pr.parse(md)

    def test_rejects_pages_it_cannot_trust(self):
        self.assertRejected("<html><body>Sign in to the Wi-Fi</body></html>")
        self.assertRejected(PAGE.replace("Base input tokens", "Batch tokens"))     # columns changed
        self.assertRejected(PAGE.replace("### Fast mode pricing", "### Speed"))    # no fast table
        self.assertRejected(PAGE.replace("| Claude Opus 5.5 | $8 USD", "| Claude Opus 9 | $8 USD"))  # unknown fast model
        self.assertRejected(PAGE.replace("$80 USD", "$90 USD", 1))                 # fast input/output ratios differ
        self.assertRejected(PAGE.replace("$5 / MTok | $8 / MTok", "$7 / MTok | $8 / MTok", 1))  # not 1.25x
        self.assertRejected(PAGE.replace("$0.20 / MTok<sup>2</sup>", "$0 / MTok"))  # zero rate

    def test_rejects_a_short_table(self):
        lines = PAGE.splitlines()
        rows = [l for l in lines if l.startswith("| Claude ") and l.count("|") == 7]
        self.assertRejected("\n".join(l for l in lines if l not in rows[5:]))

class MergeTests(unittest.TestCase):
    def test_reports_changes_and_keeps_the_rest(self):
        cur = json.loads(BUNDLED.read_text())
        cur["models"]["claude-old-1"] = dict(cur["models"]["claude-haiku-4-5"])
        parsed = pr.parse(PAGE)
        parsed["claude-opus-5-5"] = {**parsed["claude-opus-5-5"], "output": 18}
        new, report = pr.merge(cur, parsed, "2027-01-02")
        self.assertIn({"model": "claude-opus-5-5", "field": "output", "old": 20, "new": 18}, report["changes"])
        self.assertEqual(report["unlisted"], ["claude-old-1"])
        self.assertIn("claude-opus-4-1", report["added"])
        self.assertIn("claude-old-1", new["models"])
        self.assertEqual(new["_fetched"], "2027-01-02")
        for key in ("web_search_per_1k", "inference_geo_multipliers", "default_cache_write_ttl", "_notes"):
            self.assertEqual(new[key], cur[key])
        self.assertEqual(cur["models"]["claude-opus-5-5"]["output"], 20)  # input not mutated
```

- [ ] **Step 3: Run** `python3 -m unittest tests.test_price_refresh -v`. Expected: FAIL, cannot import `_price_refresh`.

- [ ] **Step 4: Implement `parse` and `merge`.**
  - Token rows: between `## Model pricing` and the next `## `. The header must name, in order: base input, 5m, 1h,
    cache hits, output. Model id from `^Claude ([A-Za-z]+) (\d+(?:\.\d+)?)` (lowercase, `.` to `-`), which ignores
    the links and footnotes. Price is the first `\$([\d.]+)` in the cell; whole numbers stay `int`.
  - `prompts over 100,000 tokens` rows become `long_context` (`threshold` plus the five rates).
  - Fast rows: between `### Fast mode pricing` and the next heading; `fast_multiplier` = fast input ÷ base input.
  - `RefreshError` for: fewer than 10 models, any rate `<= 0`, `cache_read > input`, cache writes not 1.25× / 2×
    input (tiers too), and each fast table case above.
  - `merge` deep-copies. Per model `{**old, **parsed}`, dropping `long_context` if the page no longer has a tier and
    keeping an existing `fast_multiplier` the page does not mention.

- [ ] **Step 5: Run** the same command. Expected: PASS.

- [ ] **Step 6: Commit** `git commit -m "Parse Anthropic's pricing page into pricing.json rates"`

---

### Task 3: Download, save and the POST endpoint

**Files:**
- Modify: `collectors/_price_refresh.py`, `server.py` (`run_collector`, `Handler`, module docstring)
- Test: `tests/test_price_refresh.py`

**Interfaces:**
- Consumes: `_pricing.override_path()`, `_pricing.table()`, `parse`, `merge`, `RefreshError`
- Produces: `fetch() -> str`; `refresh(today: str | None = None) -> dict` returning the `merge` report plus
  `"fetched"` and `"file"`; `POST /api/pricing/refresh` → 200 report, or `{"error": str}` with 415 (content type),
  404 (other path) or 502 (`RefreshError`)

- [ ] **Step 1: Write the failing tests.** `RefreshTests` reuses the `setUp` of `ActiveFileTests`; `today="2999-01-01"`.

```python
    def test_saves_and_applies_without_restart(self):
        self.assertFalse(self.saved.parent.exists())
        with mock.patch.object(pr, "fetch", return_value=PAGE.replace("$0.10 / MTok<sup>2</sup> | $10 / MTok", "$0.10 / MTok<sup>2</sup> | $9 / MTok")):
            report = pr.refresh(today="2999-01-01")
        self.assertEqual(report["file"], str(self.saved))
        self.assertEqual(_pricing.table()["models"]["claude-sonnet-5-5"]["output"], 9)

    def test_network_error_leaves_saved_file_alone(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            with self.assertRaisesRegex(pr.RefreshError, "offline"):
                pr.refresh()
        self.assertFalse(self.saved.exists())

    def test_second_refresh_is_refused_while_one_runs(self):
        def nested():
            with self.assertRaisesRegex(pr.RefreshError, "already running"):
                pr.refresh()
            return PAGE
        with mock.patch.object(pr, "fetch", side_effect=nested):
            pr.refresh(today="2999-01-01")
```

`EndpointTests` starts `ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)` in a daemon thread with
`server.INDEX = TranscriptIndex(<temp dir>)` and `pr.refresh` mocked, then asserts:

  - POST with `Content-Type: application/json` and body `{}` → 200, body equals the mocked report, `server._cache`
    (seeded with one entry) is empty.
  - POST with `Content-Type: text/plain` → 415 and `refresh` not called.
  - `refresh` raising `RefreshError("nope")` → 502, `{"error": "nope"}`.
  - POST `/api/other` → 404.

- [ ] **Step 2: Run** `python3 -m unittest tests.test_price_refresh -v`. Expected: FAIL.

- [ ] **Step 3: Implement.**
  - `fetch`: `urlopen` with a 15 s timeout, read at most 2 MB (larger is an error), decode UTF-8. Turn `OSError` and
    `UnicodeDecodeError` into `RefreshError`.
  - `refresh`: module lock acquired non-blocking; merge onto `_pricing.table()`; write a temp file in the target
    directory, then `os.replace`. A write failure is a `RefreshError`.
  - `server.do_POST`: call `_price_refresh.refresh` through the module so it can be mocked. On success clear
    `_cache` under `INDEX.lock`. In `run_collector`, store into `_cache` while still holding `INDEX.lock` and read
    it with `.get`, so a result priced before the refresh cannot reappear after the clear.

- [ ] **Step 4: Run** the full suite. Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "Add POST /api/pricing/refresh"`

---

### Task 4: Button, docs, release

**Files:**
- Modify: `collectors/cost_savings.py` (`"pricing"` block), `public/tabs/cost_savings.js` (rates line),
  `README.md` (Cost & savings and Layout), `CLAUDE.md` (the `pricing.json` notes), `.claude-plugin/plugin.json`
- Test: `tests/test_price_refresh.py`

**Interfaces:**
- Consumes: `_pricing.active_file()`, `POST /api/pricing/refresh`
- Produces: `data["pricing"]["file"]: str`

- [ ] **Step 1: Write the failing test:** with an empty index and `USAGE_SAVER_PRICING=os.devnull`,
  `server.run_collector("cost_savings", {})["pricing"]["file"] == str(BUNDLED)`.

- [ ] **Step 2: Run** it. Expected: FAIL with `KeyError: 'file'`.

- [ ] **Step 3: Implement.** Add the `file` key. In the JS, replace "editable in pricing.json" with the file path and
add a **Refresh prices** button. Keep the busy flag and result text in module-level variables, because every poll
rebuilds the tab; call `UI.rerender()` when the request starts and ends. The button is disabled while busy. Result
text: `N changed: model field $old → $new` (plus added and unlisted models), `Already up to date`, or the error.

- [ ] **Step 4: Docs and version.** Describe the button, the saved file and the newer-date rule; set version `0.2.0`.

- [ ] **Step 5: Run** the full suite. Expected: PASS.

- [ ] **Step 6: Check the real thing.** Start `python3 server.py --port 8799` with `USAGE_SAVER_PRICING` pointing into
the scratchpad. `curl -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8799/api/pricing/refresh`
must return 200 with no rate `changes` (they matched on 2026-12-16). Screenshot `#cost_savings` with headless Chrome
and confirm the button renders. Stop only that server.

- [ ] **Step 7: Commit** `git commit -m "Add a Refresh prices button; release 0.2.0"`
