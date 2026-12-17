"""Advisor tool: how often the stronger reviewer model is consulted, what it costs and how long it takes.

Each advisor call is a `server_tool_use` named "advisor" whose tokens are a `usage.iterations[]` entry
of type "advisor_message" (its own model, normally uncached: the whole transcript is re-sent). Those
tokens are absent from the top-level usage, so the index prices them as separate calls; they are part of
every cost total in the other tabs too. The advice itself is encrypted in the transcript and not shown.
"""
from __future__ import annotations

import time
from collections import defaultdict
from statistics import median

from ._status import stamp

MODULE = {"id": "advisor", "title": "Advisor", "order": 25}


def _r(x, n=4):
    return None if x is None else round(x, n)


def tones(data):
    s = data["summary"]
    share = s["share_pct"]
    return {
        "share": None if not s["calls"] or share is None else "bad" if share >= 25 else "watch" if share >= 10 else "good",
        "failed": "bad" if s["errors"] + s["stale_unanswered"] else None,
    }


def collect(view, params):
    calls = sorted(view.advisor_calls(), key=lambda c: c["ts"])
    total_cost = sum((m["cost"] or {}).get("total", 0.0) for m in view.messages())
    by_session = defaultdict(float)
    for m in view.messages():
        by_session[m["session_id"]] += (m["cost"] or {}).get("total", 0.0)

    span = (calls[-1]["ts"] - calls[0]["ts"]) if calls else 0
    bucket_s = 3600 if span <= 3 * 86400 else 86400
    timeline = defaultdict(lambda: {"cost": 0.0, "calls": 0})
    sessions = {}
    models = defaultdict(lambda: {"calls": 0, "cost": 0.0})
    for c in calls:
        cost = (c["cost"] or {}).get("total", 0.0)
        b = timeline[int(c["ts"] // bucket_s * bucket_s)]
        b["cost"] += cost
        b["calls"] += 1
        models[c["model"]]["calls"] += 1
        models[c["model"]]["cost"] += cost
        s = sessions.setdefault(c["session_id"], {
            "session_id": c["session_id"], "project": c["project"], "title": None, "calls": 0, "cost": 0.0,
            "input_tokens": 0, "output_tokens": 0, "first_ts": c["ts"], "last_ts": c["ts"], "prompts": set()})
        s["calls"] += 1
        s["cost"] += cost
        s["input_tokens"] += c["input_tokens"] + c["cache_creation_input_tokens"] + c["cache_read_input_tokens"]
        s["output_tokens"] += c["output_tokens"]
        s["last_ts"] = c["ts"]
        s["prompts"].add(c["prompt"])

    titles = {ctx["session_id"]: fs.title for fs, ctx in view.thread_list() if not ctx["is_subagent"]}
    session_rows = []
    for sid, s in sessions.items():
        whole = by_session.get(sid) or 0.0
        session_rows.append({**s, "title": titles.get(sid), "prompts": len(s["prompts"]), "cost": _r(s["cost"]),
                             "session_cost": _r(whole), "share_pct": _r(100 * s["cost"] / whole, 1) if whole else None,
                             "cost_per_call": _r(s["cost"] / s["calls"])})
    session_rows.sort(key=lambda r: -r["last_ts"])

    # Sessions where the tool was switched on (advisor_tool attachment), with or without calls.
    enabled = {}
    for t in view.advisor_toggles():
        e = enabled.setdefault(t["session_id"], {"session_id": t["session_id"], "project": t["project"],
                                                 "ts": t["ts"], "model": t["model"], "available": t["available"]})
        if t["ts"] >= e["ts"]:
            e.update(ts=t["ts"], model=t["model"], available=t["available"])
    unused = [e for sid, e in enabled.items() if sid not in sessions and e["available"]]

    cost = sum((c["cost"] or {}).get("total", 0.0) for c in calls)
    lats = [c["latency_s"] for c in calls if c["latency_s"] is not None]
    ins = [c["input_tokens"] + c["cache_creation_input_tokens"] + c["cache_read_input_tokens"] for c in calls]
    unpriced = sum(1 for c in calls if c["cost"] is None)
    state = view.advisor_state()
    data = {
        "builtin": state and {k: state[k] for k in ("available", "ts", "session_id", "project")},
        "summary": {
            "calls": len(calls), "cost": _r(cost), "cost_per_call": _r(cost / len(calls)) if calls else None,
            "share_pct": _r(100 * cost / total_cost, 1) if total_cost else None, "total_cost": _r(total_cost),
            "sessions": len(sessions), "enabled_sessions": len(enabled), "unused_sessions": len(unused),
            "median_latency_s": _r(median(lats), 1) if lats else None, "max_latency_s": _r(max(lats), 1) if lats else None,
            "input_tokens": sum(ins), "output_tokens": sum(c["output_tokens"] for c in calls),
            "median_input_tokens": int(median(ins)) if ins else None,
            "cache_read_tokens": sum(c["cache_read_input_tokens"] for c in calls),
            "errors": sum(1 for c in calls if c["error"]), "unanswered": sum(1 for c in calls if not c["answered"]),
            "unpriced_calls": unpriced,
            # a call still running has no result yet, so only an old one counts as failed
            "stale_unanswered": sum(1 for c in calls if not c["answered"] and not c["error"] and time.time() - c["ts"] > 600),
        },
        "models": [{"model": k, "calls": v["calls"], "cost": _r(v["cost"])} for k, v in models.items()],
        "timeline": {"bucket_s": bucket_s, "points": [{"t": t, "cost": _r(v["cost"], 6), "calls": v["calls"]}
                                                      for t, v in sorted(timeline.items())]},
        "sessions": session_rows[:100],
        "unused_sessions": sorted(unused, key=lambda e: -e["ts"])[:50],
        "recent": [{"ts": c["ts"], "session_id": c["session_id"], "project": c["project"],
                    "thread": c["agent_type"] or "main", "caller_model": c.get("caller_model"), "model": c["model"],
                    "input_tokens": c["input_tokens"] + c["cache_creation_input_tokens"] + c["cache_read_input_tokens"],
                    "cache_read": c["cache_read_input_tokens"], "output_tokens": c["output_tokens"],
                    "cost": _r((c["cost"] or {}).get("total")), "latency_s": _r(c["latency_s"], 1),
                    "status": "error" if c["error"] else ("ok" if c["answered"] else "no result")}
                   for c in reversed(calls[-100:])],
    }
    return stamp(data, tones(data))
