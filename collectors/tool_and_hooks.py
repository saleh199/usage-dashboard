"""Tool-call frequency, error rate, result bloat (chars flowing back into context), PreToolUse hook
interceptions (e.g. route-noisy-bash.py) with follow-through, hook execution latency, failure
categories and repeated identical calls.

Repeats: the same tool called with the same input (hash of the full input, key order ignored) at least
REPEAT_MIN times in one thread. `streak` is the longest run of those calls with no other tool call
in between; a streak of REPEAT_MIN or more is flagged as a loop.
"""
from __future__ import annotations

from collections import defaultdict

from .transcript_index import est_tokens
from ._status import stamp

MODULE = {"id": "tool_and_hooks", "title": "Tools & Hooks", "order": 20}

BLOAT_TOOLS = {"Bash", "Read", "Grep", "Glob", "WebFetch"}
FOLLOW_WINDOW_S = 15 * 60
REPEAT_MIN = 3

# Ordered (first match wins); matched in the first 400 chars of the lowercased error text.
# A leading "^" anchors the needle to the start of the text.
ERROR_KINDS = (
    ("permission denied", ("permission for this action was denied", "permission to use", "the user doesn't want to",
                           "user rejected", "the user declined", "denied by")),
    ("timeout", ("timed out", "timeout", "command was aborted")),
    ("non-zero exit", ("^exit code",)),
    ("tool input error", ("<tool_use_error>", "inputvalidationerror", "invalid input")),
    ("not found", ("file does not exist", "no such file", "not found", "does not exist")),
)


def error_kind(res: dict) -> str:
    """Category of an error tool_result (hook blocks are recognized structurally)."""
    if res.get("hook_block"):
        return "hook block"
    t = (res.get("error") or "").lower()
    for kind, needles in ERROR_KINDS:
        if any(t.startswith(n[1:]) if n.startswith("^") else n in t[:400] for n in needles):
            return kind
    return "other"


def _pct(a, b):
    return round(100 * a / b, 1) if b else None


def _p(vals, q):
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(q * len(s)))]


def tones(data):
    s = data["summary"]
    pct = s["error_pct"]
    return {
        "errors": None if pct is None else "bad" if pct > 10 else "watch" if pct > 3 else "good",
        "repeats": "bad" if s["loops"] else "watch" if s["repeat_waste"] else None,
    }


def collect(view, params):
    calls = sorted(view.tool_calls(), key=lambda c: c["ts"])
    tools = defaultdict(lambda: {"calls": 0, "main": 0, "subagent": 0, "errors": 0, "result_chars": 0,
                                 "max_chars": 0, "est_tokens": 0})
    bloat, blocks, failures = [], [], []
    kinds = defaultdict(lambda: {"errors": 0, "tools": defaultdict(int)})
    seqs = defaultdict(list)  # thread -> [input key, ...] in call order
    for c in calls:
        thread = (c["session_id"], c["agent_id"])
        seqs[thread].append((c["name"], c["input_hash"]))
        t = tools[c["name"]]
        t["calls"] += 1
        t["subagent" if c["is_subagent"] else "main"] += 1
        r = c["result"] or {}
        if r.get("is_error"):
            t["errors"] += 1
            k = error_kind(r)
            kinds[k]["errors"] += 1
            kinds[k]["tools"][c["name"]] += 1
            failures.append({"ts": c["ts"], "tool": c["name"], "kind": k, "thread": c["agent_type"] or "main",
                             "session_id": c["session_id"], "project": c["project"],
                             "input": (c["command"] or c.get("target") or c.get("description") or "")[:200],
                             "error": (r.get("error") or "")[:300]})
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

    repeats = _repeats(calls, seqs)

    rows = [{"tool": k, **v, "error_pct": _pct(v["errors"], v["calls"]),
             "avg_chars": v["result_chars"] // v["calls"] if v["calls"] else 0}
            for k, v in tools.items()]
    total = sum(r["calls"] for r in rows)
    data = {
        "summary": {"tool_calls": total, "errors": sum(r["errors"] for r in rows),
                    "error_pct": _pct(sum(r["errors"] for r in rows), total),
                    "hook_blocks": len(blocks), "repeat_groups": len(repeats),
                    "loops": sum(1 for r in repeats if r["loop"]),
                    "repeat_waste": sum(r["count"] - 1 for r in repeats),
                    "delegation_pct": _pct(sum(1 for b in blocks if b["delegated"]),
                                           sum(1 for b in blocks if b["delegated"] is not None))},
        "tools": sorted(rows, key=lambda r: -r["calls"]),
        "bloat_top": sorted(bloat, key=lambda b: -b["est_tokens"])[:20],
        "interceptions": sorted(blocks, key=lambda b: -b["ts"])[:100],
        "interceptions_by_target": [{"routed_to": k, **v} for k, v in sorted(by_target.items())],
        "hooks": sorted(hook_rows, key=lambda r: -(r["runs"])),
        "error_kinds": sorted(({"kind": k, "errors": v["errors"],
                                "tools": ", ".join(f"{t} {n}" for t, n in sorted(v["tools"].items(), key=lambda x: -x[1]))}
                               for k, v in kinds.items()), key=lambda r: -r["errors"]),
        "failures": sorted(failures, key=lambda f: -f["ts"])[:100],
        "repeats": repeats[:50],
    }
    return stamp(data, tones(data))


def _repeats(calls, seqs):
    groups = {}
    for c in calls:
        if c.get("server"):
            continue  # server tools (advisor: always no input) are not retry loops
        key = (c["session_id"], c["agent_id"], c["name"], c["input_hash"])
        g = groups.get(key)
        if g is None:
            g = groups[key] = {"tool": c["name"], "thread": c["agent_type"] or "main", "session_id": c["session_id"],
                               "project": c["project"], "count": 0, "errors": 0, "first_ts": c["ts"],
                               "input": (c["command"] or c.get("target") or c.get("description") or "")[:200]}
        g["count"] += 1
        g["errors"] += 1 if (c["result"] or {}).get("is_error") else 0
        g["last_ts"] = c["ts"]
    out = []
    for (sid, aid, name, h), g in groups.items():
        if g["count"] < REPEAT_MIN:
            continue
        streak = best = 0
        for k in seqs[(sid, aid)]:
            streak = streak + 1 if k == (name, h) else 0
            best = max(best, streak)
        out.append({**g, "streak": best, "loop": best >= REPEAT_MIN,
                    "span_s": round(g["last_ts"] - g["first_ts"])})
    return sorted(out, key=lambda r: (-r["loop"], -r["count"], -r["last_ts"]))
