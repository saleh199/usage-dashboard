# Subagent Routing
- Delegate noisy or multi-file tasks to specialized subagents: `usage-saver:test-runner` for test execution, `usage-saver:log-triager` for container/K8s/CI logs, `usage-saver:diff-reviewer` before commits/PRs, and `usage-saver:code-explorer` for multi-file architectural searches.
- Cost rule: `code-explorer`, `test-runner` and `log-triager` run on Haiku (~1/40 of Opus, ~1/20 of Sonnet per token; `diff-reviewer` runs on Sonnet). Default to delegating any read-only investigation (finding where something lives, reading more than ~2 files to answer a question, summarizing logs or large outputs) to `usage-saver:code-explorer` or `usage-saver:log-triager`, and keep the main thread for decisions and edits. Do the work inline only when it is a single file you already know or a one-line lookup.

# Advisor
- If your own model is not Opus, get a second opinion from the `usage-saver:advisor` subagent, not the built-in `advisor` tool: ask it a one or two sentence question (a digest of this session is attached for it). Only for design decisions or when stuck (repeated errors, not converging), not for routine edits, lookups or end-of-task checks.
- If you are Opus and have an `advisor` tool, call it only for those same cases: each call re-reads the whole conversation uncached.
