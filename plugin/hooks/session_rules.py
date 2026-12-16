#!/usr/bin/env python3
"""SessionStart: add the routing rules to the session (a plugin cannot ship a CLAUDE.md)."""
import json
import os
from pathlib import Path

rules = (Path(__file__).resolve().parent / "rules.md").read_text(encoding="utf-8")
if os.environ.get("USAGE_SAVER_NO_ROUTING", "") not in ("", "0"):
    rules = rules[rules.index("# Advisor"):]
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": rules}}))
