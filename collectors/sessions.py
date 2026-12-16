"""Session drill-down and cost per prompt.

A *prompt* is a turn-starting user message (transcript `origin.kind`: human, task-notification or
peer). Every API call belongs to the prompt in effect when it was made; a subagent run belongs to the
prompt whose turn spawned it (its meta.toolUseId -> the parent's Agent call). Calls made before the
first recorded prompt (e.g. a resumed session) are grouped as prompt -1, "(before first prompt)".

Prompt cost = all main-thread and subagent calls of that turn, priced like Cost & Savings.
claude-mem observer sessions are left out: they are claude-mem's own machinery (see its tab).
"""
from __future__ import annotations

from collections import defaultdict

from ._pricing import price
from .claude_mem import OBSERVER_PATH
from .tool_and_hooks import error_kind

MODULE = {"id": "sessions", "title": "Sessions", "order": 7}

TOP_PROMPTS = 25
MAX_EVENTS = 400


def _r(x, n=4):
    return round(x, n) if x is not None else None


def _median(vals):
    if not vals:
        return None
    s = sorted(vals)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def _new_prompt():
    return {"calls": 0, "subagent_calls": 0, "cost": 0.0, "main_cost": 0.0, "subagent_cost": 0.0,
            "first_ts": None, "last_ts": 0.0, "tools": 0, "errors": 0, "agents": set()}


def collect(view, params):
    threads = [(fs, ctx) for fs, ctx in view.thread_list() if OBSERVER_PATH not in (ctx["cwd"] or "")]
    keep = {ctx["session_id"] for _, ctx in threads}
    main_fs = {ctx["session_id"]: fs for fs, ctx in threads if not ctx["is_subagent"]}

    prompts = defaultdict(_new_prompt)            # (session, prompt index) -> aggregate
    sessions = defaultdict(lambda: {"calls": 0, "cost": 0.0, "subagent_cost": 0.0, "first_ts": None, "last_ts": 0.0,
                                    "errors": 0, "runs": set(), "project": None})
    for m in view.messages():
        if m["session_id"] not in keep or m["family"] == "synthetic":
            continue
        c = (m["cost"] or {}).get("total", 0.0)
        p = prompts[(m["session_id"], m["prompt"])]
        p["calls"] += 1
        p["cost"] += c
        p["subagent_cost" if m["is_subagent"] else "main_cost"] += c
        p["first_ts"] = m["ts"] if p["first_ts"] is None else min(p["first_ts"], m["ts"])
        p["last_ts"] = max(p["last_ts"], m["ts"])
        s = sessions[m["session_id"]]
        s["calls"] += 1
        s["cost"] += c
        s["project"] = m["project"]
        s["first_ts"] = m["ts"] if s["first_ts"] is None else min(s["first_ts"], m["ts"])
        s["last_ts"] = max(s["last_ts"], m["ts"])
        if m["is_subagent"]:
            p["subagent_calls"] += 1
            p["agents"].add(m["agent_type"] or "unknown")
            s["subagent_cost"] += c
            s["runs"].add(m["agent_id"])

    calls = [c for c in view.tool_calls() if c["session_id"] in keep]
    for c in calls:
        p = prompts.get((c["session_id"], c["prompt"]))
        if p is None:
            continue
        p["tools"] += 1
        if (c["result"] or {}).get("is_error"):
            p["errors"] += 1
            sessions[c["session_id"]]["errors"] += 1
    comps = defaultdict(list)
    for cp in view.compactions():
        if cp["session_id"] in keep and not cp["is_subagent"]:
            comps[cp["session_id"]].append(cp)

    def prompt_row(sid, idx, agg):
        fs = main_fs.get(sid)
        pr = fs.prompts[idx] if fs and 0 <= idx < len(fs.prompts) else None
        start = pr["ts"] if pr else agg["first_ts"]
        s_cost = sessions[sid]["cost"]
        return {"session_id": sid, "index": idx, "n": idx + 1 if idx >= 0 else None,
                "title": fs.title if fs else None, "project": sessions[sid]["project"],
                "ts": start, "kind": pr["kind"] if pr else None,
                "text": pr["text"] if pr else "(before first prompt)",
                "calls": agg["calls"], "subagent_calls": agg["subagent_calls"], "tools": agg["tools"],
                "errors": agg["errors"], "agents": sorted(agg["agents"]),
                "cost": _r(agg["cost"]), "main_cost": _r(agg["main_cost"]), "subagent_cost": _r(agg["subagent_cost"]),
                "duration_s": round(agg["last_ts"] - start) if start else None,
                "share_pct": _r(100 * agg["cost"] / s_cost, 1) if s_cost else None}

    rows = [prompt_row(sid, idx, agg) for (sid, idx), agg in prompts.items()]
    n_prompts = defaultdict(int)
    for sid, idx in prompts:
        n_prompts[sid] += idx >= 0
    costs = [r["cost"] for r in rows if r["index"] >= 0]

    session_rows = []
    for sid, s in sessions.items():
        fs = main_fs.get(sid)
        session_rows.append({"session_id": sid, "title": fs.title if fs else None, "project": s["project"],
                             "first_ts": s["first_ts"], "last_ts": s["last_ts"],
                             "prompts": n_prompts[sid],
                             "calls": s["calls"], "subagent_runs": len(s["runs"]), "cost": _r(s["cost"]),
                             "subagent_cost": _r(s["subagent_cost"]), "errors": s["errors"],
                             "compactions": len(comps.get(sid, []))})
    session_rows.sort(key=lambda r: -r["last_ts"])

    sel = params.get("sel") or view.session
    if sel not in sessions:
        sel = session_rows[0]["session_id"] if session_rows else None

    return {
        "summary": {"sessions": len(session_rows), "prompts": len(costs), "cost": _r(sum(s["cost"] for s in sessions.values())),
                    "avg_prompt_cost": _r(sum(costs) / len(costs)) if costs else None,
                    "median_prompt_cost": _r(_median(costs)), "max_prompt_cost": _r(max(costs)) if costs else None},
        "top_prompts": sorted(rows, key=lambda r: -(r["cost"] or 0))[:TOP_PROMPTS],
        "sessions": session_rows[:200],
        "selected": sel,
        "detail": _detail(sel, threads, main_fs, rows, calls, comps, next((r for r in session_rows if r["session_id"] == sel), None))
        if sel else None,
    }


def _detail(sid, threads, main_fs, rows, calls, comps, meta):
    prompts = sorted((r for r in rows if r["session_id"] == sid), key=lambda r: (r["index"], r["ts"] or 0))
    runs = []
    for fs, ctx in threads:
        if ctx["session_id"] != sid or not ctx["is_subagent"] or not fs.messages:
            continue
        msgs = list(fs.messages.values())
        start, end = min(m["ts"] for m in msgs), max(m["ts"] for m in msgs)
        runs.append({"agent_type": ctx["agent_type"] or "unknown", "agent_id": ctx["agent_id"],
                     "description": fs.agent_meta.get("description"), "ts": start, "duration_s": round(end - start),
                     "models": sorted({m["family"] for m in msgs if m["family"] != "synthetic"}), "calls": len(msgs) + len(fs.advisor),
                     "cost": _r(sum((price(m) or {}).get("total", 0) for m in [*msgs, *fs.advisor.values()])),
                     "prompt_n": fs.parent_prompt + 1 if fs.parent_prompt is not None else None})
    runs.sort(key=lambda r: r["ts"])

    events = []
    for r in prompts:
        if r["index"] >= 0:
            events.append({"ts": r["ts"], "kind": "prompt", "thread": "main",
                           "detail": f'#{r["n"]} {r["text"]}', "cost": r["cost"]})
    for r in runs:
        events.append({"ts": r["ts"], "kind": "subagent", "thread": r["agent_type"],
                       "detail": r["description"] or "", "cost": r["cost"]})
    for cp in comps.get(sid, []):
        events.append({"ts": cp["ts"], "kind": "compaction", "thread": "main",
                       "detail": f'{cp["trigger"] or "?"}: {cp["pre_tokens"] or "?"} → {cp["post_tokens"] or "?"} tokens', "cost": None})
    for c in calls:
        res = c["result"] or {}
        if c["session_id"] == sid and res.get("is_error"):
            events.append({"ts": c["ts"], "kind": "tool error", "thread": c["agent_type"] or "main",
                           "detail": f'{c["name"]} [{error_kind(res)}] {res.get("error") or ""}'[:300], "cost": None})
    events.sort(key=lambda e: e["ts"] or 0)

    return {
        "meta": meta,
        "prompts": prompts,
        "chart": [{"t": r["n"] or 0, "main": r["main_cost"], "subagent": r["subagent_cost"]} for r in prompts],
        "subagents": runs,
        "events": events[-MAX_EVENTS:],
        "events_truncated": max(0, len(events) - MAX_EVENTS),
    }

