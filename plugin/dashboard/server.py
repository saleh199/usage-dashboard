#!/usr/bin/env python3
"""Claude Code Observability & Token Dashboard — zero-dependency local server.

    python3 server.py [--port 8765, or $USAGE_SAVER_PORT] [--host 127.0.0.1] [--projects ~/.claude/projects]

There is no login: --host beyond loopback needs --allow-remote. Requests naming an unknown host are refused (DNS
rebinding); with --allow-remote, IP addresses and this machine's name are also accepted.

Endpoints (all accept the shared filters ?range=1h|6h|24h|7d|30d|all &project= &model= &session=):
    GET /api/modules        -> registered collectors [{id, title, order}]
    GET /api/filters        -> available projects / models / sessions for the filter bar
    GET /api/m/<id>         -> output of collector <id> (+ any module-specific params)
    GET /api/all            -> every collector in one response (handy for scripts/tests)
    GET /api/health         -> index stats (files, dedup counts, scan time, generation)
    POST /api/pricing/refresh -> re-read Anthropic's pricing page and save the rates (JSON content type)
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import mimetypes
import os
import socket
import socketserver
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from collectors import REGISTRY, _price_refresh  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402

PUBLIC = HERE / "public"
# Read once at start: after a plugin update this must still name the code that is running.
VERSION = json.loads((HERE.parent / ".claude-plugin" / "plugin.json").read_text())["version"]
RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "all": None}
FILTER_KEYS = ("range", "project", "model", "session")

INDEX: TranscriptIndex = None  # set in main()
_cache: dict = {}

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ALLOW_REMOTE = False  # set by --allow-remote


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def is_loopback(host: str) -> bool:
    return host == "localhost" or (is_ip(host) and ipaddress.ip_address(host).is_loopback)


def own_names() -> set:
    name = socket.gethostname().lower()
    short = name.split(".")[0]
    return {name, short, f"{short}.local"}


def make_view(q: dict):
    INDEX.refresh()
    secs = RANGES.get(q.get("range") or "7d", RANGES["7d"])
    since = time.time() - secs if secs else 0.0
    return INDEX.view(since=since, project=q.get("project"), model=q.get("model"), session=q.get("session"))


def run_collector(mid: str, q: dict):
    INDEX.refresh()
    key = (mid, tuple(sorted(q.items())), INDEX.generation, int(time.time() // 30))  # 30s cap for range drift
    hit = _cache.get(key)
    if hit is not None:
        return hit
    with INDEX.lock:  # refresh() mutates index state; collectors iterate it lazily
        out = REGISTRY[mid]["collect"](make_view(q), q)
        if len(_cache) > 256:
            _cache.clear()
        _cache[key] = out  # stored under the lock: a price refresh cannot be overtaken by an older result
    return out


def tab_status(q):
    out = {}
    for mid in REGISTRY:
        try:
            out[mid] = run_collector(mid, q).get("status")
        except Exception:  # one broken collector must not hide the other marks
            traceback.print_exc()
            out[mid] = None
    return out


def filters_payload(q):
    with INDEX.lock:
        view = make_view({"range": q.get("range") or "7d"})
        projects, models, sessions = set(), set(), {}
        for m in view.messages():
            projects.add(m["project"])
            if m["family"] != "synthetic":
                models.add(m["family"])
            s = sessions.setdefault(m["session_id"], {"id": m["session_id"], "project": m["project"], "last_ts": 0})
            s["last_ts"] = max(s["last_ts"], m["ts"])
        return {"ranges": list(RANGES), "projects": sorted(projects), "models": sorted(models),
                "sessions": sorted(sessions.values(), key=lambda s: -s["last_ts"])[:50]}


class Server(ThreadingHTTPServer):
    def server_bind(self):
        """HTTPServer also reverse-resolves the address for a name nothing here reads: slow DNS would stall startup."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    server_version = "cc-usage-dashboard/1.0"

    def log_message(self, fmt, *args):  # quiet: polling every 3s would flood the terminal
        if not self.path.startswith("/api/"):
            super().log_message(fmt, *args)

    def _json(self, obj, status=200):
        body = json.dumps(obj, default=list).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _host_allowed(self):
        """A page that rebinds its domain to 127.0.0.1 still sends that domain as Host."""
        try:
            name = urlparse("//" + (self.headers.get("Host") or "")).hostname
        except ValueError:
            return False
        if name in LOCAL_HOSTS or name == self.server.server_address[0]:
            return True
        # Rebinding needs a domain the attacker controls: an IP address or this machine's own name is not one.
        return ALLOW_REMOTE and bool(name) and (is_ip(name) or name in own_names())

    def do_GET(self):
        if not self._host_allowed():
            return self._json({"error": "unknown Host header"}, 403)
        u = urlparse(self.path)
        q = {k: v[-1] for k, v in parse_qs(u.query).items() if v[-1] != ""}
        try:
            if u.path == "/api/modules":
                return self._json([{k: v for k, v in m.items() if k != "collect"} for m in REGISTRY.values()])
            if u.path == "/api/filters":
                return self._json(filters_payload(q))
            if u.path == "/api/health":
                INDEX.refresh()
                return self._json({"files": len(INDEX.files), "generation": INDEX.generation,
                                   "last_scan_ms": round(INDEX.last_scan_ms, 1), "root": str(INDEX.root),
                                   "pid": os.getpid(), "app_dir": str(HERE), "version": VERSION,
                                   **make_view(q).stats()})
            if u.path == "/api/all":
                return self._json({mid: run_collector(mid, q) for mid in REGISTRY})
            if u.path == "/api/tab_status":
                return self._json(tab_status(q))
            if u.path.startswith("/api/m/"):
                mid = u.path[len("/api/m/"):]
                if mid not in REGISTRY:
                    return self._json({"error": f"unknown module {mid}"}, 404)
                return self._json(run_collector(mid, q))
            return self._static(u.path)
        except Exception as e:  # keep serving; surface the error to the UI
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        # JSON only: another website cannot send that type without a CORS preflight, which is never answered.
        if not self._host_allowed():
            return self._json({"error": "unknown Host header"}, 403)
        try:
            if urlparse(self.path).path != "/api/pricing/refresh":
                return self._json({"error": "not found"}, 404)
            if self.headers.get_content_type() != "application/json":
                return self._json({"error": "Content-Type must be application/json"}, 415)
            self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1024))
            report = _price_refresh.refresh()
            with INDEX.lock:
                _cache.clear()
            return self._json(report)
        except _price_refresh.RefreshError as e:
            return self._json({"error": str(e)}, 502)
        except Exception as e:
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _static(self, path):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        f = (PUBLIC / rel).resolve()
        if PUBLIC not in f.parents or not f.is_file():
            return self._json({"error": "not found"}, 404)
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    global INDEX, ALLOW_REMOTE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("USAGE_SAVER_PORT") or 8765))
    ap.add_argument("--projects", default=None, help="transcript root (default ~/.claude/projects)")
    ap.add_argument("--allow-remote", action="store_true",
                    help="permit a --host that other machines can reach; there is no login")
    a = ap.parse_args()
    if not is_loopback(a.host):
        if not a.allow_remote:
            ap.error(f"--host {a.host!r} would let other machines read your transcripts; "
                     "add --allow-remote if you mean that")
        ALLOW_REMOTE = True
        print("WARNING: no login. Anyone who can reach this port can read your transcripts.", file=sys.stderr)
    INDEX = TranscriptIndex(a.projects)
    t0 = time.time()
    INDEX.refresh(force=True)
    print(f"Indexed {len(INDEX.files)} transcript files in {time.time() - t0:.2f}s from {INDEX.root}")
    print(f"Collectors: {', '.join(REGISTRY)}")
    print(f"Dashboard: http://{a.host}:{a.port}/")
    Server((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
