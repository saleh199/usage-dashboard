"""Tool-call frequency, error rate, result bloat (chars flowing back into context), PreToolUse hook
interceptions (e.g. route-noisy-bash.py) with follow-through, and hook execution latency."""
from __future__ import annotations

from collections import defaultdict

from .transcript_index import est_tokens

MODULE = {"id": "tool_and_hooks", "title": "Tools & Hooks", "order": 20}

BLOAT_TOOLS = {"Bash", "Read", "Grep", "Glob", "WebFetch"}
FOLLOW_WINDOW_S = 15 * 60


def _pct(a, b):
    return round(100 * a / b, 1) if b else None


def _p(vals, q):
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(q * len(s)))]


def collect(view, params):
    calls = list(view.tool_calls())
    tools = defaultdict(lambda: {"calls": 0, "main": 0, "subagent": 0, "errors": 0, "result_chars": 0,
                                 "max_chars": 0, "est_tokens": 0})
    bloat, blocks = [], []
    for c in calls:
        t = tools[c["name"]]
        t["calls"] += 1
        t["subagent" if c["is_subagent"] else "main"] += 1
        r = c["result"] or {}
        if r.get("is_error"):
            t["errors"] += 1
        ch = r.get("chars", 0)
        et = est_tokens(r) if r else 0
        t["est_tokens"] += et
        t["result_chars"] += ch
        t["max_chars"] = max(t["max_chars"], ch)
        if c["name"] in BLOAT_TOOLS and et:
            bloat.append({"tool": c["name"], "chars": ch, "est_tokens": et, "images": r.get("images", 0),
                          "thread": c["agent_type"] or "main", "session_id": c["session_id"],
                          "project": c["project"], "ts": c["ts"],
                          "detail": (c["command"] or c.get("target") or c.get("description") or "")[:160]})
        if r.get("hook_block"):
            blocks.append({**r["hook_block"], "ts": c["ts"], "session_id": c["session_id"],
                           "project": c["project"], "thread": c["agent_type"] or "main",
                           "command": (c["command"] or "")[:200]})

    # Follow-through: after a block that names a subagent, did that session spawn it?
    spawned = defaultdict(list)  # (session, agent_type) -> [first_ts]
    for fs, ctx in view.thread_list():
        if ctx["is_subagent"] and fs.messages:
            first = min(m["ts"] for m in fs.messages.values())
            spawned[(ctx["session_id"], ctx["agent_type"])].append(first)
    for b in blocks:
        tgt = b.get("routed_to")
        ts = [t for t in spawned.get((b["session_id"], tgt), []) if 0 <= t - b["ts"] <= FOLLOW_WINDOW_S]
        b["delegated"] = bool(ts) if tgt else None
        b["delegated_after_s"] = round(min(ts) - b["ts"], 1) if ts else None

    by_target = defaultdict(lambda: {"blocks": 0, "delegated": 0})
    for b in blocks:
        k = b.get("routed_to") or "(none)"
        by_target[k]["blocks"] += 1
        by_target[k]["delegated"] += 1 if b["delegated"] else 0

    hooks = defaultdict(list)
    fails = defaultdict(int)
    for h in view.hook_runs():
        key = (h["event"], h["command"][:120])
        if h["duration_ms"] is not None:
            hooks[key].append(h["duration_ms"])
        else:
            hooks.setdefault(key, [])
        if str(h["exit_code"]) not in ("0", "None"):
            fails[key] += 1
    hook_rows = [{"event": e, "command": cmd, "runs": len(v), "avg_ms": round(sum(v) / len(v)) if v else None,
                  "p95_ms": _p(v, .95), "max_ms": max(v) if v else None, "nonzero_exits": fails[(e, cmd)]}
                 for (e, cmd), v in hooks.items()]

    rows = [{"tool": k, **v, "error_pct": _pct(v["errors"], v["calls"]),
             "avg_chars": v["result_chars"] // v["calls"] if v["calls"] else 0}
            for k, v in tools.items()]
    total = sum(r["calls"] for r in rows)
    return {
        "summary": {"tool_calls": total, "errors": sum(r["errors"] for r in rows),
                    "error_pct": _pct(sum(r["errors"] for r in rows), total),
                    "hook_blocks": len(blocks),
                    "delegation_pct": _pct(sum(1 for b in blocks if b["delegated"]),
                                           sum(1 for b in blocks if b["delegated"] is not None))},
        "tools": sorted(rows, key=lambda r: -r["calls"]),
        "bloat_top": sorted(bloat, key=lambda b: -b["est_tokens"])[:20],
        "interceptions": sorted(blocks, key=lambda b: -b["ts"])[:100],
        "interceptions_by_target": [{"routed_to": k, **v} for k, v in sorted(by_target.items())],
        "hooks": sorted(hook_rows, key=lambda r: -(r["runs"])),
    }
