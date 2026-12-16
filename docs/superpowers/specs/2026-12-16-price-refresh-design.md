# Price refresh button

## Intent

`pricing.json` goes out of date when Anthropic changes prices, and updating it means typing rates by hand. Each
person should be able to update their own dashboard with one click, without waiting for a plugin release.

## Goals, non-goals, anti-goals

- **Goals:** a Refresh prices button that reads Anthropic's pricing page, shows what changed, and applies it without
  a restart. The result survives plugin updates.
- **Non-goals:** scheduled or automatic refresh, price history (old calls are re-priced at current rates, as today),
  cloud-platform, batch or CCU pricing.
- **Anti-goals:** a half-parsed page silently changing cost figures; any network request the user did not ask for.

## Constraints

Python stdlib and vanilla JS only. Tests use no network. Must run on Python 3.9.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. Button in the dashboard (chosen)** | Each person fixes their own copy at once. Adds the server's first outbound request and first POST endpoint. |
| B. Maintainer script that rewrites the repo file | Every change is reviewed, but teammates stay outdated until they update the plugin. |
| C. Automatic background refresh | Rejected: figures would change without anyone noticing. |

The user picked A.

## Design

**Source.** `https://platform.claude.com/docs/en/about-claude/pricing.md`, hardcoded. Timeout and size cap.

**Where it is saved.** `~/.claude/usage-saver/pricing.json`, overridable with `USAGE_SAVER_PRICING` (tests use this
so a refreshed machine does not change their results). The server uses whichever of the saved and bundled files has
the newer `_fetched` date (saved file on a tie), and reloads when either changes. Deleting the saved file goes back
to the bundled rates.

**What changes.** Only `models` and `_fetched`. Other settings are kept from the file in use. A model the page no
longer lists is kept, because old transcripts still need its price. Written to a temp file, then renamed.

**Parsing.** New module `collectors/_price_refresh.py`:

- Token rates from the table under "Model pricing", with footnotes and parentheticals stripped.
  "Claude Opus 5.5" becomes `claude-opus-5-5`.
- The two Haiku 5.5 rows become the base rates plus `long_context`, with the threshold read from the row label.
- `fast_multiplier` is fast input ÷ base input from the fast mode table; output must give the same ratio.

**Validation.** Nothing is saved, and the button shows the reason, unless: at least 10 models parsed; every rate is
above zero; cache read ≤ input; cache writes are 1.25× (5m) and 2× (1h) input; every model in the current file that
the page does not list is carried over.

**Endpoint.** `POST /api/pricing/refresh`, requiring `Content-Type: application/json` so another website cannot
trigger it. One refresh at a time, and the transcript index is not locked during the download. On success the
collector cache is cleared and the response lists each changed, added or kept-but-unlisted model.

**UI.** On the Cost & Savings tab, the rates line shows the fetch date and the file in use, with the button beside
it. After a click: "N changed: model, field, old → new", "Already up to date", or the error.

**Release.** README update, `plugin.json` version 0.2.0.

## Tests

- Parsing a trimmed copy of today's page reproduces the current `pricing.json` rates for every shared model.
- A broken table, a missing fast-mode match and a bad rate each leave the old file in place.
- The newer of the saved and bundled files wins.
- The endpoint rejects a request without the JSON content type.

## My calls (change any of these)

- The retired Opus 4.1, Opus 4 and Sonnet 4 get added from the page. One side effect: an unknown future
  `claude-opus-4-x` id would be priced at Opus 4 rates instead of showing as unpriced.
- Web search price and the data residency multiplier are not refreshed; they stay as written in the file.
- Once a refresh has happened, hand edits to the bundled `pricing.json` are ignored until a release carries a newer
  `_fetched` date.

## Left to the builder

Function names, exact wording and styling, and how the change list is laid out.
