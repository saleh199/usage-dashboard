#!/usr/bin/env python3
"""SessionStart: start the dashboard if nothing serves its port. Prints nothing and never fails the session.

A server started by an older version of this plugin is replaced. Any other holder of the port, including a
copy run from a git checkout, is left alone.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"


def port() -> int:
    return int(os.environ.get("USAGE_SAVER_PORT") or 8765)


def listening(p: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, p)) == 0


def health(p: int) -> dict:
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # HTTP_PROXY must not see loopback
    try:
        with direct.open(f"http://{HOST}:{p}/api/health?range=1h", timeout=3) as r:
            return json.load(r)
    except (OSError, ValueError):
        return {}


def version_tuple(v) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in str(v or "0").split("."))


def outdated(running: dict, root: Path = ROOT) -> bool:
    """True only for an older install of this plugin: a sibling version directory with a lower version."""
    app = running.get("app_dir")
    if not app or Path(app).parent != root.parent:
        return False
    mine = json.loads((root / ".claude-plugin" / "plugin.json").read_text())["version"]
    theirs = str(running.get("version"))
    # Installed copies live in directories named after their version; side-by-side git checkouts do not.
    if root.name != mine or Path(app).name != theirs:
        return False
    return version_tuple(theirs) < version_tuple(mine)


def runs_server(pid, app) -> bool:
    """The pid comes from an HTTP response, so confirm it is a local process running that server.py."""
    if not isinstance(pid, int) or pid <= 1:
        return False
    cmd = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=3)
    return str(Path(app) / "server.py") in cmd.stdout


def start(p: int, log) -> None:
    subprocess.Popen([sys.executable, "-u", str(ROOT / "server.py"), "--port", str(p)], cwd=str(ROOT),
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)


def main() -> None:
    data = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path(tempfile.gettempdir()) / "usage-saver")
    data.mkdir(parents=True, exist_ok=True)
    with open(data / "dashboard.log", "a") as log:
        p = port()
        if listening(p):
            running = health(p)
            if not outdated(running):
                if "dedup_messages" not in running:
                    print(f"port {p} is taken or not answering; set USAGE_SAVER_PORT if it is not the dashboard",
                          file=log)
                return
            if not runs_server(running.get("pid"), running["app_dir"]):
                print(f"port {p} reports an older dashboard that is not a local process; leaving it", file=log)
                return
            os.kill(running["pid"], signal.SIGTERM)
            for _ in range(20):
                if not listening(p):
                    break
                time.sleep(0.1)
        start(p, log)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the dashboard is optional: a session must start regardless
        print(f"usage-saver: dashboard not started: {e}", file=sys.stderr)
