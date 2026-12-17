#!/usr/bin/env python3
"""End-to-end verification of the subagent routing setup, using the running dashboard API.

    python3 plugin/dashboard/verify_routing.py [--session <id>] [--url http://127.0.0.1:8765] [--hook plugin/hooks/route_noisy_bash.py]

Checks:
  1. route_noisy_bash.py blocks noisy commands (exit 2, names the right subagent) and lets quiet ones through.
  2. Every agent defined by the plugin or in ~/.claude/agents has >= 1 run in the session, linked to the parent session.
  3. Every run used the model its definition asks for (frontmatter `model:`).
  4. Hook interceptions were recorded in the transcript and attributed to the right subagent.
  5. Streaming dedup is active (raw assistant lines > deduplicated API calls).
"""
import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

HOOK_CASES = [  # (command, expected exit, expected routed agent or None)
    ("pytest tests/", 2, "usage-saver:test-runner"),
    ("npx vitest run", 2, "usage-saver:test-runner"),
    ("cd app && npm test", 2, "usage-saver:test-runner"),
    ("go test ./...", 2, "usage-saver:test-runner"),
    ("docker logs api-1", 2, "usage-saver:log-triager"),
    ("kubectl -n prod logs pod/web-0", 2, "usage-saver:log-triager"),
    ("gh run view 123 --log", 2, "usage-saver:log-triager"),
    ("pytest -q", 0, None),
    ("npx vitest run --reporter=dot", 0, None),
    ("ls -la", 0, None),
    ("git status", 0, None),
    ("echo pytest-is-great", 0, None),
]

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8765")
    ap.add_argument("--session", help="session id to verify (default: most recent)")
    ap.add_argument("--hook", default=str(Path(__file__).resolve().parent.parent / "hooks/route_noisy_bash.py"))
    a = ap.parse_args()

    print("1. Hook unit cases:", a.hook)
    for cmd, want, agent in HOOK_CASES:
        p = subprocess.run([sys.executable, a.hook], input=json.dumps({"tool_input": {"command": cmd}}),
                           capture_output=True, text=True, timeout=10)
        ok = p.returncode == want and (agent is None or f"`{agent}`" in p.stderr)
        check(f"{cmd!r} -> exit {want}" + (f" ({agent})" if agent else ""), ok,
              "" if ok else f"got exit {p.returncode}: {p.stderr.strip()[:120]}")

    sid = a.session or get(f"{a.url}/api/filters?range=24h")["sessions"][0]["id"]
    q = f"range=all&session={sid}"
    print(f"\nSession {sid}")
    mr = get(f"{a.url}/api/m/model_routing?{q}")
    th = get(f"{a.url}/api/m/tool_and_hooks?{q}")
    health = get(f"{a.url}/api/health?{q}")

    print("2/3. Agent routing (definition vs observed):")
    for ag in mr["agents"]:
        if not ag["defined"] or (ag["agent_type"] == "usage-saver:advisor" and not ag["runs"]):  # only when consulted
            continue
        check(f"{ag['agent_type']}: ran ({ag['runs']} run(s), {ag['calls']} calls)", ag["runs"] >= 1)
        check(f"{ag['agent_type']}: model {ag['expected_model']} == observed {ag['observed_models']}",
              ag["status"] in ("ok", "inherit"), ag["status"])
    linked = all(r["session_id"] == sid for r in mr["recent_runs"])
    check(f"all {len(mr['recent_runs'])} subagent runs linked to parent session", linked and bool(mr["recent_runs"]))

    print("4. Hook interceptions recorded in transcript:")
    targets = {r["routed_to"]: r for r in th["interceptions_by_target"]}
    for agent in ("usage-saver:test-runner", "usage-saver:log-triager"):
        n = targets.get(agent, {}).get("blocks", 0)
        check(f"blocks routed to {agent}: {n}", n >= 1)
    for b in th["interceptions"]:
        print(f"        · {b['command'][:60]!r:64} -> {b['routed_to']}  delegated={b['delegated']}")

    print("5. Streaming dedup:")
    check(f"raw assistant lines {health['raw_assistant_lines']} > deduped calls {health['dedup_messages']}",
          health["raw_assistant_lines"] > health["dedup_messages"])

    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
