---
name: python-changes
description: Use when writing or changing Python in this repository (hooks, collectors, server, tests), before editing the code.
---

# Changing Python here

Review findings in this repo are mostly missed cases, not style. Find the cases before the reviewer does.

## Before the code

Write these as tests first, and watch them fail:

- **Every spelling of the input.** For a parser or regex: quoted, escaped, indented, multi-line, continued with `\`,
  inside a comment, unterminated, and the form that looks similar but must not match.
- **Both directions.** What must now match, and what must still not.
- **Empty and filtered data.** A collector row with no calls, and each `View` filter (`range`, `project`, `model`,
  `session`) leaving only part of a thread, such as only its advisor records.

## After the code

- **Changed data:** grep for every reader of the field or dict: the other collectors, `public/tabs/*.js`, `tones`.
- **Changed hook rule:** check who it now blocks, including the agents in `plugin/agents/` doing what their prompt
  tells them to. Replay real Bash commands from `TranscriptIndex` through the old hook (`git show HEAD:<path>`)
  and the new one, and read every command whose result differs.
- **Changed `plugin/`:** teammates get it only with a version bump and a `CHANGELOG.md` entry. Say if there is none.

## Limits

Python 3.9, standard library only, `unittest`. No `X | None` annotations without `from __future__ import annotations`.
Match the surrounding code; a docstring or comment says why, not what.
