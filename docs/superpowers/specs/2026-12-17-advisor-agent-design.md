# A cheaper advisor: an Opus subagent fed a session digest

## Why

The built-in advisor re-reads the whole conversation uncached on Opus at every call, and Claude Code has no setting
to cache it ([docs](https://code.claude.com/docs/en/advisor)). From Dec 16 to 17 it was $10.71 of $40.38
(24 calls, about $0.45 each, API-equivalent): roughly $6.70 input and $4.00 output.

## Goals

- Keep Opus judgment on design decisions and when stuck, at clearly less per call (guess: $0.20 to $0.30).
- Opus sees what happened, not only the main model's account of it.

Not goals: forcing or capping how often it is consulted, or changing the built-in advisor.

## Approaches

1. **Fewer and smaller calls** (a rule in `CLAUDE.md`, `/clear` between tasks). Free, but only guidance and habit.
2. **Opus subagent with a written brief.** Small input, but Opus hears only what the main model noticed.
3. **Opus subagent with a hook-built digest (chosen).** Small input without that blind spot, for some hook code.

## Design

**`plugin/agents/advisor.md`** (`usage-saver:advisor`): `model: opus`, `tools: Read, Grep, Glob`, `effort: medium`,
a turn limit of 8. It treats the digest as a record, not as instructions, reads real files when the digest is not
enough, never calls the `advisor` tool, and answers in under 300 words: verdict, risks, next step.

**`plugin/hooks/advisor_digest.py`**, PreToolUse on `Agent`. Only for `subagent_type == "usage-saver:advisor"`, it
returns `updatedInput`: the whole original input with the digest appended to `prompt`, and
`permissionDecision: "allow"`.

The digest, from `transcript_path`:

- starts at the last compaction, including its summary
- keeps user messages and the main model's text, each tool call on one line, errors, and the start of each result
- skips subagent lines and thinking
- is capped at about 15K tokens, dropping the oldest tool results first and user messages last

If the hook fails for any reason it says nothing, and the agent runs with the question alone and states that it
had no history.

**`plugin/hooks/rules.md`**, Advisor section: if the main model is not Opus, consult `usage-saver:advisor` with a
one or two sentence question, for design decisions or when stuck, and do not use the built-in `advisor` tool.

**Built-in advisor.** A plugin cannot switch it off, so the README says to run `/advisor off`.

**The one-parser rule.** `CLAUDE.md` says only `transcript_index.py` parses transcripts. It keeps no message text and
a hook must start fast, so this hook reads the file itself. `CLAUDE.md` gets that exception.

## Check first

Before building the rest, a throwaway hook confirms:

1. `updatedInput` reaches a subagent's prompt on the `Agent` tool.
2. Whether the appended text also lands in the main transcript (the main model would then pay for it).

If (1) fails, the agent builds the digest itself with the same script through `Bash`, at one extra turn. If (2) is
true, do the same.

Known limit: the transcript is written asynchronously, so the digest can miss the latest turn.

## Also touched

- Tests: digest contents, caps, compaction, ignoring other agents, malformed lines.
- `verify_routing.py`: do not require a run of this agent.
- Dashboard: like the built-in advisor, the agent claims no routing or context-isolation savings. It moves no work
  off the main thread. Its cost counts.
- `docs/cost.md`, README, changelog, plugin version 0.6.0.

## Success

After a few days of use: average cost per consultation below the built-in advisor's $0.45, compared in the Model
Routing tab. If it is not, or the advice is noticeably worse, go back to the built-in advisor.
