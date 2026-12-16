#!/usr/bin/env python3
"""SessionStart: add the routing rules to the session (a plugin cannot ship a CLAUDE.md)."""
import json
from pathlib import Path

rules = (Path(__file__).resolve().parent / "rules.md").read_text(encoding="utf-8")
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": rules}}))
