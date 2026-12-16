#!/usr/bin/env python3
"""SessionStart: install claude-mem if it's missing and tell the user. Never fails the session.

A disabled claude-mem is only warned about. When the plugin list can't be read, nothing is installed.
"""
import json
import shutil
import subprocess
import sys
from typing import Optional

INSTALL = ["plugin", "install", "claude-mem", "--marketplace", "thedotmack/claude-mem", "--scope", "user"]
LIST_TIMEOUT = 15
INSTALL_TIMEOUT = 90  # with two LIST_TIMEOUTs, below this hook's timeout in hooks.json


INSTALLED = "usage-saver: claude-mem was missing, so I installed it. Restart Claude Code to activate it."


def run(claude: str, args: list, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run([claude, *args], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=timeout)


def installed_copies(claude: str) -> Optional[list]:
    """The claude-mem entries of `claude plugin list`, or None when the list can't be read."""
    try:
        p = run(claude, ["plugin", "list", "--json"], LIST_TIMEOUT)
        if p.returncode:
            return None
        plugins = json.loads(p.stdout)
        if not isinstance(plugins, list):
            return None
        return [x for x in plugins if x["id"].startswith("claude-mem@")]
    except (OSError, ValueError, subprocess.TimeoutExpired, KeyError, TypeError, AttributeError):
        return None


def install(claude: str) -> str:
    try:
        p = run(claude, INSTALL, INSTALL_TIMEOUT)
        if not p.returncode:
            return INSTALLED
        reason = p.stderr.strip() or p.stdout.strip() or f"exit code {p.returncode}"
    except subprocess.TimeoutExpired:
        reason = f"timed out after {INSTALL_TIMEOUT} s"
    except OSError as e:
        reason = str(e)
    if any(x.get("enabled") for x in installed_copies(claude) or []):  # another session got there first
        return INSTALLED
    return (f"usage-saver: claude-mem is required, and installing it failed: {reason}\n"
            f"Run it yourself: claude {' '.join(INSTALL)}")


def check() -> Optional[str]:
    """The warning to show, or None."""
    claude = shutil.which("claude")
    if not claude:
        return None
    copies = installed_copies(claude)
    if copies is None or any(x.get("enabled") for x in copies):
        return None
    if copies:
        return f"usage-saver: claude-mem is disabled. Enable it with: claude plugin enable {copies[0]['id']}"
    return install(claude)


def main() -> None:
    message = check()
    if message:
        print(json.dumps({"systemMessage": message}))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # claude-mem is not worth a failed session start
        print(f"usage-saver: claude-mem check failed: {e}", file=sys.stderr)
