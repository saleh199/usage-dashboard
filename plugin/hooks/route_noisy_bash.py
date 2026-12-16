#!/usr/bin/env python3
import json
import os
import re
import sys

if os.environ.get("USAGE_SAVER_NO_ROUTING", "") not in ("", "0"):
    sys.exit(0)

data = json.load(sys.stdin)
cmd = data.get("tool_input", {}).get("command", "")
# Subagent calls carry agent_type (absent on the main thread). The agents these commands are routed
# to must be allowed to run them, or the routing would block its own target.
# Plugin agents arrive as "usage-saver:test-runner", so compare the part after the last ":".
agent = (data.get("agent_type") or "").rsplit(":", 1)[-1]

# 1. Route log-reading tools (containers, Kubernetes, CI, system, cloud, live streams) to log-triager.
#    Plain tail/cat/grep on a file stay allowed so quick looks don't need a subagent.
log_pattern = re.compile(
    r"(?:^|[;&|]\s*|\$\()\s*"
    r"(?:"
    r"docker(?:\s+-[a-zA-Z0-9-]+(?:\s+\S+)?)*\s+(?:logs|compose\s+logs)"
    r"|kubectl(?:\s+--?[a-zA-Z0-9-]+(?:=\S+|\s+\S+)?)*\s+(?:logs|describe(?:\s+pod|\s+pods)?)"
    r"|gh\s+run\s+view\b.*--log"
    r"|podman(?:\s+-[a-zA-Z0-9-]+(?:\s+\S+)?)*\s+logs"
    r"|stern\b"
    r"|glab\s+ci\s+(?:trace|view)\b"
    r"|journalctl\b"
    r"|log\s+(?:show|stream|collect)\b"
    r"|aws(?:\s+--?\S+(?:\s+\S+)?)*\s+logs\s"
    r"|gcloud(?:\s+\S+)*?\s+logging\s+(?:read|tail)\b"
    r"|az\s+monitor\s+(?:log-analytics|activity-log)\b"
    r"|(?:heroku|fly|flyctl|vercel|railway)\s+logs\b"
    r"|tail\b(?:\\\n|[^|;&\n])*\s(?:-[a-zA-Z]*[fF][a-zA-Z]*\b|--follow\b)"
    r")"
)

if agent != "log-triager" and log_pattern.search(cmd):
    sys.stderr.write(
        "Blocked log-reading command to protect main-session context. "
        "Delegate this inspection to the `usage-saver:log-triager` subagent instead.\n"
    )
    sys.exit(2)

# 2. Route test suite executions to test-runner (allow explicit quiet/minimal invocations)
test_runner_pattern = re.compile(
    r"(?:^|[;&|]\s*|\$\()\s*"
    r"(?:(?:npx|pnpm|yarn|bunx)\s+)?"
    r"(?:"
    r"vitest(?:\s+run)?"
    r"|jest"
    r"|pytest"
    r"|go\s+test"
    r"|cargo\s+test"
    r"|npm\s+(?:run\s+)?test(?::\S+)?"
    r")"
    r"(?=\s|$)"
)

quiet_flags_pattern = re.compile(
    r"(?:--reporter(?:=|\s+)dot\b|--silent\b|\s-q(?:\s|$)|--tb(?:=|\s+)short\b)"
)

if agent != "test-runner" and test_runner_pattern.search(cmd) and not quiet_flags_pattern.search(cmd):
    sys.stderr.write(
        "Blocked direct test execution to protect main-session context. "
        "Delegate test execution to the `usage-saver:test-runner` subagent instead.\n"
    )
    sys.exit(2)

sys.exit(0)

