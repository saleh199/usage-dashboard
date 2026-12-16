"""claude-mem plugin: what it costs and what it does.

Sources
  ~/.claude-mem/claude-mem.db (opened read-only; override with CLAUDE_MEM_DB)
    observer_model_calls  every LLM call claude-mem's observer made, with full usage -> priced exactly
    observations / session_summaries / user_prompts / tool_uses / file_context_injections / sdk_sessions
  ~/.claude-mem/observer-health.json
  Claude Code transcripts (via the shared View)
    hook_success with a claude-mem command     -> hook runs and blocking time
    hook_additional_context text from claude-mem -> tokens injected into your sessions; estimated cost =
        tokens x (one cache write + one cache read for every later main-thread call until compaction),
        at that session's main-model rates

Observer sessions also appear as ordinary transcripts (projects under ~/.claude-mem/observer-sessions),
so they are counted in the other tabs too; this tab uses the database as the source of truth for
observer cost because it covers calls that never reach a transcript.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from ._pricing import price, rates_for, table
from ._status import stamp

MODULE = {"id": "claude_mem", "title": "claude-mem", "order": 40}

HOME = Path(os.environ.get("CLAUDE_MEM_HOME") or Path.home() / ".claude-mem")
MARKERS = re.compile(r"claude-mem|Claude-Mem|cmem\.ai|prior observations|RULES-AND-TOOLS\.md|# \$CMEM", re.I)
OBSERVER_PATH = ".claude-mem/observer-sessions"


def _db_path() -> Path:
    return Path(os.environ.get("CLAUDE_MEM_DB") or HOME / "claude-mem.db")


def _r(x, n=4):
    return round(x, n) if isinstance(x, float) else x


def _pct(vals, q):
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(q * len(s)))]


def is_claude_mem_text(text: str) -> bool:
    return bool(MARKERS.search(text or ""))


def _scope(view, con, tables):
    """(project basename or None, sdk_sessions ids for the session filter or None)."""
    proj = os.path.basename(view.project.rstrip("/")) if view.project else None
    sess_ids = None
    if view.session and "sdk_sessions" in tables:
        sess_ids = [r[0] for r in con.execute("select id from sdk_sessions where content_session_id=?", (view.session,))]
    return proj, sess_ids


def _observer_rows(con, tables, view, proj, sess_ids):
    """observer_model_calls in range and filters, each priced like a transcript call."""
    if "observer_model_calls" not in tables:
        return []
    has_sessions = "sdk_sessions" in tables
    sql = ("select o.*, " + ("s.content_session_id csid" if has_sessions else "null csid") +
           " from observer_model_calls o " +
           ("left join sdk_sessions s on s.id = o.session_db_id " if has_sessions else "") +
           "where o.ended_at_epoch >= ?")
    args = (int(view.since * 1000),)
    if proj and has_sessions:
        sql, args = sql + " and s.project = ?", (*args, proj)
    if sess_ids is not None:
        sql += f" and o.session_db_id in ({','.join('?' * len(sess_ids)) or 'NULL'})"
        args = (*args, *sess_ids)
    out = []
    for r in con.execute(sql, args):
        cw, cw1h = r["cache_creation_tokens"] or 0, r["cache_creation_1h_tokens"] or 0
        m = {"model": r["model"], "input_tokens": r["input_tokens"] or 0, "cache_creation_input_tokens": cw,
             "cache_read_input_tokens": r["cache_read_tokens"] or 0, "output_tokens": r["output_tokens"] or 0,
             "cache_write_1h": cw1h, "cache_write_5m": max(0, cw - cw1h)}
        fam = next((f for f in ("opus", "sonnet", "haiku", "fable") if f in (r["model"] or "")), "other")
        if view.model and view.model not in (fam, r["model"]):
            continue
        out.append({"ts": r["ended_at_epoch"] / 1000, "model": r["model"], "family": fam, "usage": m,
                    "cost": price(m), "nocache": (price(m, cache=False) or {}).get("total", 0.0),
                    "calls": r["call_count"] or 1, "billing": r["billing"], "reported": r["has_reported_usage"],
                    "content_session_id": r["csid"]})
    return out


def observer_calls(view):
    """Priced observer calls from claude-mem.db for this view, or None when the DB is unavailable."""
    path = _db_path()
    if not path.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return None
    con.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        return _observer_rows(con, tables, view, *_scope(view, con, tables))
    except sqlite3.Error:
        return None
    finally:
        con.close()


def _db_section(view, params):
    path = _db_path()
    if not path.exists():
        return {"available": False, "path": str(path)}
    since_ms = int(view.since * 1000)
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}

        # Scope: project (DB stores the cwd basename) and session (content_session_id).
        proj, sess_ids = _scope(view, con, tables)
        mem_ids = None
        if view.session and "sdk_sessions" in tables:
            mem_ids = [r["memory_session_id"] for r in con.execute(
                "select memory_session_id from sdk_sessions where content_session_id=?", (view.session,))]

        def scope(sql, args, proj_col="project", sess_col=None, sess_vals=None):
            if proj and proj_col:
                sql += f" and {proj_col} = ?"
                args = (*args, proj)
            if sess_vals is not None and sess_col:
                sql += f" and {sess_col} in ({','.join('?' * len(sess_vals)) or 'NULL'})"
                args = (*args, *sess_vals)
            return sql, args

        out = {"available": True, "path": str(path)}

        # --- observer LLM calls, priced -------------------------------------------------
        calls = {"calls": 0, "rows": 0, "cost": 0.0, "input": 0, "cache_write": 0, "cache_read": 0, "output": 0,
                 "unreported": 0}
        by_model, billing, timeline = defaultdict(lambda: {"calls": 0, "cost": 0.0, "tokens": 0}), Counter(), defaultdict(float)
        rows = _observer_rows(con, tables, view, proj, sess_ids)
        span = (max(r["ts"] for r in rows) - min(r["ts"] for r in rows)) if rows else 0
        bucket_s = 3600 if span <= 3 * 86400 else 86400
        for r in rows:
            m, cost, n = r["usage"], r["cost"]["total"] if r["cost"] else 0.0, r["calls"]
            calls["calls"] += n
            calls["rows"] += 1
            calls["cost"] += cost
            calls["input"] += m["input_tokens"]
            calls["cache_write"] += m["cache_creation_input_tokens"]
            calls["cache_read"] += m["cache_read_input_tokens"]
            calls["output"] += m["output_tokens"]
            calls["unreported"] += 0 if r["reported"] else 1
            bm = by_model[r["model"] or "unknown"]
            bm["calls"] += n
            bm["cost"] += cost
            bm["tokens"] += (m["input_tokens"] + m["cache_creation_input_tokens"] + m["cache_read_input_tokens"]
                             + m["output_tokens"])
            billing[r["billing"] or "unknown"] += n
            timeline[int(r["ts"] // bucket_s * bucket_s)] += cost
        out["observer"] = {**{k: _r(v) for k, v in calls.items()}, "billing": dict(billing),
                           "by_model": [{"model": k, **{f: _r(x) for f, x in v.items()}} for k, v in by_model.items()],
                           "timeline": {"bucket_s": bucket_s,
                                        "points": [{"t": t, "cost": round(v, 6)} for t, v in sorted(timeline.items())]}}

        # --- what it produced ------------------------------------------------------------
        def count(table_, epoch_col, extra="", proj_col="project", sess_col=None, sess_vals=None):
            if table_ not in tables:
                return None
            sql, args = scope(f"select count(*) from {table_} where {epoch_col} >= ? {extra}", (since_ms,),
                              proj_col, sess_col, sess_vals)
            return con.execute(sql, args).fetchone()[0]

        obs_types, discovery = [], 0
        if "observations" in tables:
            sql, args = scope("select type, count(*) n, sum(discovery_tokens) d from observations where created_at_epoch >= ?",
                              (since_ms,), "project", "memory_session_id", mem_ids)
            for r in con.execute(sql + " group by type order by n desc", args):
                obs_types.append({"type": r["type"], "count": r["n"], "discovery_tokens": r["d"] or 0})
                discovery += r["d"] or 0
        summaries = count("session_summaries", "created_at_epoch", sess_col="memory_session_id", sess_vals=mem_ids)
        if "session_summaries" in tables:
            sql, args = scope("select coalesce(sum(discovery_tokens),0) from session_summaries where created_at_epoch >= ?",
                              (since_ms,), "project", "memory_session_id", mem_ids)
            discovery += con.execute(sql, args).fetchone()[0]
        out["produced"] = {
            "observations": sum(o["count"] for o in obs_types), "by_type": obs_types,
            "summaries": summaries,
            "prompts_captured": count("user_prompts", "created_at_epoch", proj_col=None,
                                      sess_col="content_session_id", sess_vals=[view.session] if view.session else None),
            "tool_uses_captured": count("tool_uses", "created_at_epoch", sess_col="content_session_id",
                                        sess_vals=[view.session] if view.session else None),
            "file_context_injections": count("file_context_injections", "injected_at_epoch", proj_col=None,
                                             sess_col="session_id", sess_vals=[view.session] if view.session else None),
            "discovery_tokens": discovery,
        }
        if "sdk_sessions" in tables:
            sql, args = scope("select platform_source p, count(*) n from sdk_sessions where started_at_epoch >= ?", (since_ms,),
                              "project", "content_session_id", [view.session] if view.session else None)
            out["sessions_by_platform"] = {r["p"] or "unknown": r["n"] for r in con.execute(sql + " group by p", args)}
        return out
    except sqlite3.Error as e:
        return {"available": False, "path": str(path), "error": f"{type(e).__name__}: {e}"}
    finally:
        con.close()


def plugin_hook_commands() -> dict:
    """command string as transcripts record it (command + args joined, ${CLAUDE_PLUGIN_ROOT} unexpanded)
    -> {"plugin", "async"},
    from every installed plugin under ~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/hooks/hooks.json."""
    out = {}
    root = Path(os.environ.get("CLAUDE_PLUGINS_DIR") or Path.home() / ".claude" / "plugins") / "cache"
    for hj in root.glob("*/*/*/hooks/hooks.json"):
        plugin = hj.parent.parent.parent.name
        try:
            data = json.loads(hj.read_text())
        except (OSError, ValueError):
            continue
        for groups in (data.get("hooks") or {}).values():
            for g in groups or []:
                for h in g.get("hooks") or []:
                    if isinstance(h.get("command"), str):
                        cmd = " ".join([h["command"], *map(str, h.get("args") or [])])
                        out[cmd] = {"plugin": plugin, "async": bool(h.get("async"))}
    return out


def _main_model(fs):
    c = Counter(m["model"] for m in fs.messages.values() if rates_for(m["model"]))
    return c.most_common(1)[0][0] if c else None


def injected_context(view):
    """Context claude-mem injected into your (non-observer) sessions, with the estimated cost of carrying it:
    tokens x (one cache write + one cache read per later main-thread call until compaction), main-model rates.
    Returns (rows by hook, totals, samples, est cost by session)."""
    threads = {(ctx["session_id"], ctx["agent_id"]): fs for fs, ctx in view.thread_list()}
    inj_rows = defaultdict(lambda: {"count": 0, "chars": 0, "tokens": 0, "est_cost": 0.0})
    inj_total = {"count": 0, "tokens": 0, "est_cost": 0.0}
    by_session, samples = defaultdict(float), []
    t = table()
    for inj in view.injections():
        if OBSERVER_PATH in (inj["cwd"] or "") or not is_claude_mem_text(inj["head"]):
            continue
        tokens = inj["chars"] // 4
        mfs = threads.get((inj["session_id"], None))
        est = 0.0
        mm = _main_model(mfs) if mfs else None
        if mm:
            _, r = rates_for(mm)
            ttl = mfs.cache_write_ttl() or t.get("default_cache_write_ttl")
            write = r["cache_write_1h"] if ttl == "1h" else r["cache_write_5m"]
            est = tokens * (write + mfs.later_calls(inj["ts"]) * r["cache_read"]) / 1e6
        row = inj_rows[inj["name"] or inj["event"]]
        row["count"] += 1
        row["chars"] += inj["chars"]
        row["tokens"] += tokens
        row["est_cost"] += est
        inj_total["count"] += 1
        inj_total["tokens"] += tokens
        inj_total["est_cost"] += est
        by_session[inj["session_id"]] += est
        if len(samples) < 8:
            samples.append({"ts": inj["ts"], "hook": inj["name"], "session_id": inj["session_id"],
                            "tokens": tokens, "preview": inj["head"][:160]})
    return inj_rows, inj_total, samples, by_session


def tones(data):
    health = data["health"]
    s = data.get("summary") or {}
    # observer health is global, so only show it when claude-mem did something in this range
    active = s.get("hook_runs") or s.get("injections") or s.get("observer_cost")
    if not data["installed"] or not active or not isinstance(health, dict):
        return {"observer": None}
    return {"observer": "bad" if health.get("consecutiveFailures") else "good"}


def collect(view, params):
    db = _db_section(view, params)

    # Hooks run by claude-mem (blocking time comes from hook_success durations).
    hooks = defaultdict(list)
    owners = plugin_hook_commands()
    for h in view.hook_runs():
        cmd = h["command"] or ""
        if (owners.get(cmd) or {}).get("plugin") == "claude-mem" or "claude-mem" in cmd:
            hooks[(h["event"], cmd)].append(h["duration_ms"] or 0)
    hook_rows = [{"event": e, "command": c, "runs": len(v), "total_s": round(sum(v) / 1000, 1),
                  "avg_ms": round(sum(v) / len(v)), "p95_ms": _pct(v, .95), "max_ms": max(v),
                  "blocking": not (owners.get(c) or {}).get("async", False)}
                 for (e, c), v in hooks.items()]
    hook_rows.sort(key=lambda r: -r["total_s"])

    inj_rows, inj_total, samples, _ = injected_context(view)

    # Observer sessions that also show up as Claude Code transcripts (counted in the other tabs).
    obs_tx = {"sessions": set(), "calls": 0, "cost": 0.0}
    your_cost = 0.0  # everything that is not a claude-mem observer session
    for m in view.messages():
        if OBSERVER_PATH not in (m["cwd"] or ""):
            your_cost += (m["cost"] or {}).get("total", 0.0)
        else:
            obs_tx["sessions"].add(m["session_id"])
            obs_tx["calls"] += 1
            obs_tx["cost"] += (m["cost"] or {}).get("total", 0.0)

    health = None
    try:
        health = json.loads((HOME / "observer-health.json").read_text())
    except (OSError, ValueError):
        pass

    observer_cost = (db.get("observer") or {}).get("cost") if db.get("available") else obs_tx["cost"]
    observer_cost = observer_cost or 0.0
    data = {
        "installed": db.get("available") or bool(hook_rows) or bool(obs_tx["sessions"]),
        "db": db,
        "health": health,
        "summary": {
            "observer_cost": _r(observer_cost),
            "injected_cost_est": _r(inj_total["est_cost"]),
            "total_cost_est": _r(observer_cost + inj_total["est_cost"]),
            "your_cost": _r(your_cost),
            "share_pct": round(100 * (observer_cost + inj_total["est_cost"]) / your_cost, 1) if your_cost else None,
            "injected_tokens": inj_total["tokens"], "injections": inj_total["count"],
            "hook_runs": sum(r["runs"] for r in hook_rows),
            "hook_time_s": round(sum(r["total_s"] for r in hook_rows if r["blocking"]), 1),
            "observer_source": "claude-mem.db" if db.get("available") else "transcripts",
        },
        "hooks": hook_rows,
        "injections_by_hook": sorted(({"hook": k, **{f: _r(v) for f, v in r.items()}} for k, r in inj_rows.items()),
                                     key=lambda r: -r["tokens"]),
        "injection_samples": samples,
        "observer_in_transcripts": {"sessions": len(obs_tx["sessions"]), "calls": obs_tx["calls"],
                                    "cost": _r(obs_tx["cost"])},
    }
    return stamp(data, tones(data))
