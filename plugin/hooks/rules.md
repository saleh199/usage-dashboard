# Subagent Routing
- Delegate noisy or multi-file tasks to specialized subagents: `usage-saver:test-runner` for test execution, `usage-saver:log-triager` for container/K8s/CI logs, `usage-saver:diff-reviewer` before commits/PRs, and `usage-saver:code-explorer` for multi-file architectural searches.
- Cost rule: `code-explorer`, `test-runner` and `log-triager` run on Haiku (~1/40 of Opus, ~1/20 of Sonnet per token; `diff-reviewer` runs on Sonnet). Default to delegating any read-only investigation (finding where something lives, reading more than ~2 files to answer a question, summarizing logs or large outputs) to `usage-saver:code-explorer` or `usage-saver:log-triager`, and keep the main thread for decisions and edits. Do the work inline only when it is a single file you already know or a one-line lookup.

# Advisor
- If you have an `advisor` tool, call it only for design decisions or when stuck (repeated errors, not converging). Skip it for routine edits, lookups and end-of-task checks: each call re-reads the whole conversation uncached on the advisor model.
