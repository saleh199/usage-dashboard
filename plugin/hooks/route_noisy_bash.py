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

HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(\\?)(['\"]?)([A-Za-z_][\w.-]*)\3")
RUNS_A_SHELL = re.compile(r"(?:^|[\s;&|/])(?:bash|sh|zsh|dash|ksh|ssh)(?=\s|$|<)")


def without_heredoc_data(cmd):
    """Drop heredoc bodies that are only data (a file being written, a script for python), so a command quoted
    in them is not mistaken for one being run. Bodies fed to a shell stay, and so do bodies with an unquoted
    delimiter that hold a "$(", which the shell runs. So does anything after a "<<" that has no closing line, such as a shift in arithmetic."""
    lines, kept, i = cmd.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        start = i - 1
        while start and lines[start - 1].endswith("\\"):
            start -= 1
        if RUNS_A_SHELL.search(" ".join(lines[start:i])):
            continue
        for match in HEREDOC.finditer(line):
            dash, word = match.group(1), match.group(4)
            expands = not (match.group(2) or match.group(3))
            # Only "<<-" lets the closing line be indented, and only with tabs.
            end = next((j for j in range(i, len(lines))
                        if (lines[j].lstrip("\t") if dash else lines[j]) == word), None)
            if end is None:
                break
            if expands and any("$(" in body for body in lines[i:end]):
                kept.extend(lines[i:end])
            kept.append(lines[end])
            i = end + 1
    return "\n".join(kept)


# The parts of a command that decide whether a newline ends it, in the order they must be tried.
SHELL_TOKEN = re.compile(
    r"(?P<continuation>\\\n)"
    r"|\\."
    r"|(?P<comment>(?<![^\s;&|()])#[^\n]*)"
    r"|(?P<quoted>'[^']*'|\"(?:\\.|[^\"\\])*\")",
    re.DOTALL,
)


def one_command_per_line(cmd):
    """Join the lines that do not end a command (after a backslash, or inside quotes), so that every newline
    left starts a new one. Comments are dropped, so an apostrophe in one does not open a quote."""
    def join(match):
        if match.group("continuation"):
            return " "
        if match.group("comment"):
            return ""
        return match.group(0).replace("\n", " ")

    return SHELL_TOKEN.sub(join, cmd)


cmd = one_command_per_line(without_heredoc_data(cmd))

# 1. Route log-reading tools (containers, Kubernetes, CI, system, cloud, live streams) to log-triager.
#    Plain tail/cat/grep on a file stay allowed so quick looks don't need a subagent.
log_pattern = re.compile(
    r"(?:^|[;&|\n]\s*|\$\()\s*"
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
    r"|tail\b[^|;&\n]*\s(?:-[a-zA-Z]*[fF][a-zA-Z]*\b|--follow\b)"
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
    r"(?:^|[;&|\n]\s*|\$\()\s*"
    r"(?:(?:npx|pnpm|yarn|bunx)\s+)?"
    r"(?:"
    r"vitest(?:\s+run)?"
    r"|jest"
    r"|pytest"
    r"|go\s+test"
    r"|cargo\s+test"
    r"|npm\s+(?:run\s+)?test(?::\S+)?"
    r"|python(?:3(?:\.\d+)?)?\s+-m\s+unittest"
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

