"""Cost (API list-price equivalent, from pricing.json) and savings from prompt caching, subagent
model routing, and subagent context isolation (estimate).

Definitions, per deduplicated API call:
  cost            price(call) - exact token-type rates incl. 5m/1h cache writes, Haiku >100K tier,
                  fast mode, inference_geo and web search.
  cache savings   price(call, cache=False) - cost   (all prompt tokens at the base input rate)
  routing savings for subagent calls on a model other than the session's main model:
                  price(call, model=main_model) - cost   (same token counts assumed)
  isolation (est) per subagent run: tokens the run kept out of the main context
                  (its tool-result chars / 4 + its output tokens) x (one cache write + one cache read
                  for every later main-thread call until the next compaction), at main-model rates.
  claude-mem      observer calls priced from ~/.claude-mem/claude-mem.db (exact; replaces the observer-session
                  transcripts, which only hold a fraction of those calls) + context it injected into your
                  sessions (est., same method as isolation). The injected part is already inside your sessions'
                  cost, so it is shown as "of which", never added twice.
  wasted cache    (estimate) per call, cache-write tokens that no later call in the same thread read
                  before the write's TTL ran out: min(written, prefix - max later cache_read within TTL),
                  prefix = cache_read + cache_write of the writing call. Writes still inside their TTL
                  (or not yet read in full) are "pending", not wasted. Cost = what those writes were billed; premium = that cost
                  minus the same tokens at the plain input rate. Reads from other threads (a shared
                  system-prompt prefix) are not seen, so this leans high.
  idle gaps       (estimate) for each pair of consecutive same-model calls in a thread: gap = time between them,
                  carried = earlier context the later call resends = min(prefix, its cache_read + cache_write),
                  rebuilt = min(its cache_write, prefix - its cache_read). A gap longer than the cache TTL
                  with rebuilt > 0 costs rebuilt x (write rate - read rate). TTL comparison: the same calls
                  priced with every cache write at 5m vs at 1h; a 5m-1h gap counts carried as read under 1h
                  and rewritten under 5m, every other call keeps its actual read/write split. Gaps are
                  measured between response timestamps, so breaks near a TTL boundary can be misfiled.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict

from ._pricing import active_file, price, rates_for, table, unit_rates
from .claude_mem import OBSERVER_PATH, injected_context, observer_calls
from .transcript_index import prompt_leg
from .transcript_index import est_tokens
from ._status import stamp

MODULE = {"id": "cost_savings", "title": "Cost & Savings", "order": 5}

PARTS = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output", "web_search")


def _r(x, n=4):
    return round(x, n) if x is not None else None


CONSULTANT = "usage-saver:advisor"  # a second opinion, not offloaded work: it claims no savings


def _main_model(fs):
    c = Counter(m["model"] for m in fs.messages.values() if rates_for(m["model"]))
    return c.most_common(1)[0][0] if c else None


TTL_S = {"5m": 300, "1h": 3600}


CACHE_TOKENS = ("input_tokens", "write_5m_tokens", "write_1h_tokens", "cache_read_tokens")


def _hit_rate(t):
    """Share of prompt tokens (input + cache writes + cache reads) served from the cache, in percent."""
    prompt = sum(t[k] for k in CACHE_TOKENS)
    return _r(100 * t["cache_read_tokens"] / prompt, 1) if prompt else None


def cache_waste(threads, since, now=None, ok=lambda m: True):
    """Unread cache writes per thread (see module docstring). Returns (totals, rows)."""
    now = time.time() if now is None else now
    default_ttl = table().get("default_cache_write_ttl") or "5m"
    tot = {"tokens": 0, "cost": 0.0, "premium": 0.0, "written": 0, "pending_tokens": 0}
    rows = []
    for fs, ctx in threads:
        if OBSERVER_PATH in (ctx["cwd"] or ""):
            continue
        msgs = sorted((m for m in fs.messages.values() if rates_for(m["model"])), key=lambda m: m["seq"])
        # Writes are filtered by model; reads by any model in the thread still count as reads.
        row = {"tokens": 0, "cost": 0.0, "premium": 0.0, "written": 0, "calls": 0, "last_call_tokens": 0}
        for i, m in enumerate(msgs):
            cw = m["cache_creation_input_tokens"]
            if not cw or m["ts"] < since or not ok(m):
                continue
            w1h, w5m = m["cache_write_1h"] or 0, m["cache_write_5m"] or 0
            ttl = TTL_S["1h" if w1h > w5m or (not (w1h or w5m) and default_ttl == "1h") else "5m"]
            end = prompt_leg(m)
            best = end["cache_read_input_tokens"]  # a later leg of this response already read the earlier one's write
            for n in msgs[i + 1:]:
                if n["ts"] - m["ts"] > ttl:
                    break
                best = max(best, prompt_leg(n, first=True)["cache_read_input_tokens"])
            unread = min(cw, max(0, end["cache_read_input_tokens"] + end["cache_creation_input_tokens"] - best))
            row["written"] += cw
            if now - m["ts"] < ttl:
                tot["pending_tokens"] += unread  # TTL still running: it may yet be read
                continue
            if not unread:
                continue
            share = unread / cw
            probe = {"model": m["model"], "input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0,
                     "cache_creation_input_tokens": unread, "cache_write_1h": w1h * share, "cache_write_5m": w5m * share,
                     "speed": m["speed"], "inference_geo": m["inference_geo"]}
            cost = price(probe)["total"]
            row["tokens"] += unread
            row["cost"] += cost
            row["premium"] += cost - price(probe, cache=False)["total"]
            row["calls"] += 1
            if i == len(msgs) - 1:
                row["last_call_tokens"] += unread
        for k in ("tokens", "cost", "premium", "written"):
            tot[k] += row[k]
        if row["tokens"]:
            rows.append({"session_id": ctx["session_id"], "thread": ctx["agent_type"] or "main",
                         "project": ctx["project"], "calls": row["calls"], "wasted_tokens": row["tokens"],
                         "written_tokens": row["written"], "wasted_pct": _r(100 * row["tokens"] / row["written"], 1),
                         "cost": _r(row["cost"]), "premium": _r(row["premium"]),
                         "last_call_tokens": row["last_call_tokens"]})
    rows.sort(key=lambda r: -r["cost"])
    return tot, rows


GAP_BUCKETS = ((300, "< 5 min"), (900, "5–15 min"), (1800, "15–30 min"), (3600, "30–60 min"),
               (7200, "1–2 h"), (float("inf"), "> 2 h"))


def _ttl_split(m, default_ttl):
    """(5m, 1h) cache-write tokens of a call; a missing or partial split goes to the default TTL, as in price()."""
    cw, w1h, w5m = m["cache_creation_input_tokens"], m["cache_write_1h"] or 0, m["cache_write_5m"] or 0
    rest = max(0, cw - w1h - w5m)
    return (w5m, w1h + rest) if default_ttl == "1h" else (w5m + rest, w1h)


def idle_gaps(threads, since, ok=lambda m: True):
    """Cost of breaks longer than the cache TTL, and the same calls under an all-5m vs all-1h cache
    (estimate; see module docstring). Returns a JSON-ready dict."""
    default_ttl = table().get("default_cache_write_ttl") or "5m"
    buckets = [{"bucket": label, "gaps": 0, "carried_tokens": 0, "rebuilt_tokens": 0, "rebuild_cost": 0.0}
               for _, label in GAP_BUCKETS]
    tot = {"rebuilt_tokens": 0, "rebuild_cost": 0.0, "rebuilds": 0, "gaps_over_ttl": 0,
           "cache_5m": 0.0, "cache_1h": 0.0, "premium_1h": 0.0, "avoided_by_1h": 0.0,
           "written_5m": 0, "written_1h": 0}
    events = []
    for fs, ctx in threads:
        if OBSERVER_PATH in (ctx["cwd"] or ""):
            continue
        msgs = sorted((m for m in fs.messages.values() if rates_for(m["model"])), key=lambda m: m["seq"])
        thread_ttl = fs.cache_write_ttl() or default_ttl
        prev = {}  # per model: each model has its own cache, so a switch is not a break
        for b in msgs:
            a, prev[b["model"]] = prev.get(b["model"]), b
            if b["ts"] < since or not ok(b):
                continue
            u = unit_rates(b)
            cw, cr = b["cache_creation_input_tokens"], b["cache_read_input_tokens"]
            w5m, w1h = _ttl_split(b, default_ttl)
            tot["written_1h"] += w1h
            tot["written_5m"] += w5m
            mid = False  # a 5m-1h break: read under a 1h cache, rewritten under a 5m one
            if a is not None:
                gap = b["ts"] - a["ts"]
                end, start = prompt_leg(a), prompt_leg(b, first=True)
                prefix = end["cache_read_input_tokens"] + end["cache_creation_input_tokens"]
                start_cr, start_cw = start["cache_read_input_tokens"], start["cache_creation_input_tokens"]
                carried = min(prefix, start_cr + start_cw)          # earlier context this call resends
                rebuilt = min(start_cw, max(0, prefix - start_cr))  # ...that had to be written again
                a5, a1 = _ttl_split(a, default_ttl)  # the earlier call's writes; a pure read keeps the thread's TTL
                ttl = "1h" if a1 > a5 else "5m" if a5 else thread_ttl
                w = u["cache_write_" + ttl]
                bk = buckets[next(i for i, (hi, _) in enumerate(GAP_BUCKETS) if gap < hi)]
                bk["gaps"] += 1
                bk["carried_tokens"] += carried
                mid = TTL_S["5m"] < gap <= TTL_S["1h"]
                if gap > TTL_S[ttl]:
                    tot["gaps_over_ttl"] += 1
                    if rebuilt:
                        extra = rebuilt * (w - u["cache_read"])
                        bk["rebuilt_tokens"] += rebuilt
                        bk["rebuild_cost"] += extra
                        tot["rebuilt_tokens"] += rebuilt
                        tot["rebuild_cost"] += extra
                        tot["rebuilds"] += 1
                        events.append({"ts": b["ts"], "session_id": ctx["session_id"],
                                       "thread": ctx["agent_type"] or "main", "project": ctx["project"],
                                       "gap_s": round(gap), "ttl": ttl, "model": b["model"],
                                       "rebuilt_tokens": rebuilt, "cost": extra})
            if mid:
                reread = max(0, cr - prompt_leg(b, first=True)["cache_read_input_tokens"])  # later legs' reads
                new = cr + cw - carried - reread
                c5, c1 = (new + carried) * u["cache_write_5m"], new * u["cache_write_1h"] + carried * u["cache_read"]
                c5, c1 = c5 + reread * u["cache_read"], c1 + reread * u["cache_read"]
                tot["premium_1h"] += new * (u["cache_write_1h"] - u["cache_write_5m"])
                tot["avoided_by_1h"] += carried * (u["cache_write_5m"] - u["cache_read"])
            else:  # same reads and writes under either TTL, only the write rate differs
                c5, c1 = cw * u["cache_write_5m"], cw * u["cache_write_1h"]
                c5, c1 = c5 + cr * u["cache_read"], c1 + cr * u["cache_read"]
                tot["premium_1h"] += cw * (u["cache_write_1h"] - u["cache_write_5m"])
            tot["cache_5m"] += c5
            tot["cache_1h"] += c1
    for bk in buckets:
        bk["rebuild_cost"] = _r(bk["rebuild_cost"])
    events.sort(key=lambda e: -e["cost"])
    for e in events:
        e["cost"] = _r(e["cost"])
    written = tot["written_5m"] + tot["written_1h"]
    return {"rebuilt_tokens": tot["rebuilt_tokens"], "rebuild_cost_est": _r(tot["rebuild_cost"]),
            "rebuilds": tot["rebuilds"], "gaps_over_ttl": tot["gaps_over_ttl"],
            "share_1h_pct": _r(100 * tot["written_1h"] / written, 1) if written else None,
            "cache_cost_5m_est": _r(tot["cache_5m"]), "cache_cost_1h_est": _r(tot["cache_1h"]),
            "premium_1h_est": _r(tot["premium_1h"]), "avoided_by_1h_est": _r(tot["avoided_by_1h"]),
            "net_1h_saves_est": _r(tot["cache_5m"] - tot["cache_1h"]),
            "buckets": buckets, "events": events[:50]}


def tones(data):
    pct = data["cache_waste"]["wasted_pct"] or 0
    return {"waste": None if not data["summary"]["calls"] else "watch" if pct > 20 else "good"}


def collect(view, params):
    threads = list(view.thread_list())
    main_fs = {ctx["session_id"]: fs for fs, ctx in threads if not ctx["is_subagent"]}
    main_model = {sid: _main_model(fs) for sid, fs in main_fs.items()}

    totals = {"cost": 0.0, "nocache": 0.0, "routing_savings": 0.0, "calls": 0, "unpriced_calls": 0,
              "main_cost": 0.0, "subagent_cost": 0.0}
    unpriced = Counter()
    by_model = defaultdict(lambda: {"calls": 0, **{p: 0.0 for p in PARTS}, **{k: 0 for k in CACHE_TOKENS}, "total": 0.0, "nocache": 0.0})
    by_agent = defaultdict(lambda: {"runs": set(), "calls": 0, "cost": 0.0, "on_main": 0.0,
                                    "routing_savings": 0.0, "isolation_savings": 0.0, "advisor_cost": 0.0, "models": set()})
    sessions = defaultdict(lambda: {"calls": 0, "cost": 0.0, "cache_savings": 0.0, "routing_savings": 0.0,
                                    "isolation_savings": 0.0, "claude_mem": 0.0, "project": None,
                                    "last_ts": 0})
    obs_db = observer_calls(view)  # None when claude-mem.db is unavailable -> fall back to its transcripts
    mem = {"observer_cost": 0.0, "observer_calls": 0, "source": "claude-mem.db" if obs_db is not None else "transcripts"}
    msgs = []
    for m in view.messages():
        if OBSERVER_PATH in (m["cwd"] or ""):
            if obs_db is not None:
                continue  # counted from the DB below
            m = {**m, "claude_mem": True}
        msgs.append(m)
    for r in obs_db or []:  # shaped like a transcript call, so the loop below prices it the same way
        msgs.append({"ts": r["ts"], "model": r["model"], "family": r["family"], "cost": r["cost"],
                     "nocache": r["nocache"], "calls": r["calls"], "is_subagent": False, "usage": r["usage"],
                     "session_id": r["content_session_id"], "project": None, "claude_mem": True})
    span = (max(m["ts"] for m in msgs) - min(m["ts"] for m in msgs)) if msgs else 0
    bucket_s = 3600 if span <= 3 * 86400 else 86400
    timeline = defaultdict(lambda: defaultdict(float))

    default_ttl = table().get("default_cache_write_ttl") or "5m"
    for m in msgs:
        c = m["cost"]
        if c is None:
            if m["family"] != "synthetic":
                totals["unpriced_calls"] += 1
                unpriced[m["model"]] += 1
            continue
        nc = m["nocache"] if "nocache" in m else price(m, cache=False)["total"]
        n = m.get("calls", 1)
        totals["calls"] += n
        totals["cost"] += c["total"]
        totals["nocache"] += nc
        bm = by_model[c["priced_as"]]
        bm["calls"] += n
        for p in PARTS:
            bm[p] += c[p]
        bm["total"] += c["total"]
        bm["nocache"] += nc
        u = m.get("usage", m)  # claude-mem rows keep their token counts under "usage"
        w5m, w1h = _ttl_split(u, default_ttl)
        for k, v in zip(CACHE_TOKENS, (u["input_tokens"], w5m, w1h, u["cache_read_input_tokens"])):
            bm[k] += v
        if m.get("claude_mem"):
            mem["observer_cost"] += c["total"]
            mem["observer_calls"] += n
            timeline[int(m["ts"] // bucket_s * bucket_s)]["claude_mem"] += c["total"]
            if m["session_id"]:
                sessions[m["session_id"]]["claude_mem"] += c["total"]
            continue
        totals["subagent_cost" if m["is_subagent"] else "main_cost"] += c["total"]
        s = sessions[m["session_id"]]
        s["calls"] += 1
        s["cost"] += c["total"]
        s["cache_savings"] += nc - c["total"]
        s["project"] = m["project"]
        s["last_ts"] = max(s["last_ts"], m["ts"])
        timeline[int(m["ts"] // bucket_s * bucket_s)][m["family"]] += c["total"]
        if m["is_subagent"] and m.get("advisor"):
            by_agent[m["agent_type"] or "unknown"]["advisor_cost"] += c["total"]
        elif m["is_subagent"]:  # the advisor's model is not a routing choice, so it stays out of these
            a = by_agent[m["agent_type"] or "unknown"]
            a["runs"].add(m["agent_id"])
            a["calls"] += 1
            a["cost"] += c["total"]
            a["models"].add(m["family"])
            mm = None if m["agent_type"] == CONSULTANT else main_model.get(m["session_id"])
            on_main = price(m, model=mm)["total"] if mm else c["total"]
            a["on_main"] += on_main
            a["routing_savings"] += on_main - c["total"]
            s["routing_savings"] += on_main - c["total"]
            totals["routing_savings"] += on_main - c["total"]

    # Context-isolation estimate, per subagent run that has calls in range.
    isolation_total = 0.0
    runs = []
    for fs, ctx in threads:
        if not ctx["is_subagent"] or ctx["agent_type"] == CONSULTANT:
            continue
        in_range = [m for m in fs.messages.values() if m["ts"] >= view.since]
        mfs = main_fs.get(ctx["session_id"])
        mm = main_model.get(ctx["session_id"])
        if not in_range or not mfs or not mm:
            continue
        end = max(m["ts"] for m in fs.messages.values())
        kept = sum(est_tokens(r) for r in fs.tool_results.values()) + sum(m["output_tokens"] for m in fs.messages.values())
        later = mfs.later_calls(end)
        _, r = rates_for(mm)
        ttl = mfs.cache_write_ttl() or table().get("default_cache_write_ttl")
        write = r["cache_write_1h"] if ttl == "1h" else r["cache_write_5m"]
        est = kept * (write + later * r["cache_read"]) / 1e6
        isolation_total += est
        by_agent[ctx["agent_type"] or "unknown"]["isolation_savings"] += est
        sessions[ctx["session_id"]]["isolation_savings"] += est
        runs.append({"agent_type": ctx["agent_type"], "session_id": ctx["session_id"], "kept_tokens": kept,
                     "later_main_calls": later, "isolation_savings": _r(est), "main_model": mm})

    # Context claude-mem injected into your sessions (estimate; already part of their cost above).
    _, inj_total, _, inj_by_session = injected_context(view)
    for sid, est in inj_by_session.items():
        sessions[sid]["claude_mem"] += est
    mem_total = mem["observer_cost"] + inj_total["est_cost"]
    # Observer calls for sessions outside the view (or none) have no session row of their own.
    sessions = {k: v for k, v in sessions.items() if k and v["calls"]}

    # Reconciliation against Claude Code's own cost-state (all time, per thread file).
    recon = []
    for rc in view.reported_costs():
        fs = next(f for f, c in threads if c["session_id"] == rc["session_id"] and c["agent_id"] == rc["agent_id"])
        computed = sum((price(m) or {}).get("total", 0) for m in [*fs.messages.values(), *fs.advisor.values()])
        recon.append({"session_id": rc["session_id"], "thread": rc["agent_type"] or "main", "project": rc["project"],
                      "reported_usd": _r(rc["reported_usd"]), "computed_usd": _r(computed),
                      "delta_pct": _r(100 * (computed - rc["reported_usd"]) / rc["reported_usd"], 1)
                      if rc["reported_usd"] else None})
    recon.sort(key=lambda r: -(r["reported_usd"] or 0))

    rec_tot = {"reported": sum(r["reported_usd"] or 0 for r in recon), "computed": sum(r["computed_usd"] or 0 for r in recon)}
    for r in recon:
        r["not_in_transcript_usd"] = _r((r["reported_usd"] or 0) - (r["computed_usd"] or 0))
    creds = Counter(fs.credential for fs, _ in threads if fs.credential)
    cache_sav = totals["nocache"] - totals["cost"]
    waste, waste_rows = cache_waste(threads, view.since, ok=view._ok_model)
    gaps = idle_gaps(threads, view.since, ok=view._ok_model)
    t = table()
    cache_tok = {k: sum(v[k] for v in by_model.values()) for k in CACHE_TOKENS}
    data = {
        "pricing": {"source": t.get("_source"), "fetched": t.get("_fetched"),
                    "file": str(active_file()),
                    "billing": "subscription login: API-equivalent cost, not billed per token"
                    if creds and set(creds) == {"login"} else "API list price (your contract may differ)"},
        "summary": {
            "cost": _r(totals["cost"]), "calls": totals["calls"], "unpriced_calls": totals["unpriced_calls"],
            "unpriced_models": dict(unpriced), "main_cost": _r(totals["main_cost"]),
            "subagent_cost": _r(totals["subagent_cost"]),
            "cache_savings": _r(cache_sav),
            "cache_savings_pct": _r(100 * cache_sav / totals["nocache"], 1) if totals["nocache"] else None,
            "routing_savings": _r(totals["routing_savings"]), "isolation_savings_est": _r(isolation_total),
            "cost_per_call": _r(totals["cost"] / totals["calls"], 5) if totals["calls"] else None,
            "claude_code_cost": _r(totals["main_cost"] + totals["subagent_cost"]),
        },
        "cache_tokens": {
            "input": cache_tok["input_tokens"], "write_5m": cache_tok["write_5m_tokens"],
            "write_1h": cache_tok["write_1h_tokens"], "read": cache_tok["cache_read_tokens"],
            "hit_rate_pct": _hit_rate(cache_tok),
        },
        "cache_waste": {
            "wasted_tokens": waste["tokens"], "written_tokens": waste["written"],
            "wasted_pct": _r(100 * waste["tokens"] / waste["written"], 1) if waste["written"] else None,
            "cost_est": _r(waste["cost"]), "premium_est": _r(waste["premium"]),
            "pending_tokens": waste["pending_tokens"], "threads": waste_rows[:50],
        },
        "idle_gaps": gaps,
        "claude_mem": {
            "observer_cost": _r(mem["observer_cost"]), "observer_calls": mem["observer_calls"], "source": mem["source"],
            "injected_cost_est": _r(inj_total["est_cost"]), "injected_tokens": inj_total["tokens"],
            "total_est": _r(mem_total),
            "share_pct": _r(100 * mem_total / totals["cost"], 1) if totals["cost"] else None,
        },
        "scenarios": [
            {"scenario": "Actual (with caching + subagent routing)", "cost": _r(totals["cost"])},
            {"scenario": "Subagents on the main model", "cost": _r(totals["cost"] + totals["routing_savings"])},
            {"scenario": "Subagent work done in main context (est.)",
             "cost": _r(totals["cost"] + totals["routing_savings"] + isolation_total)},
            {"scenario": "No prompt caching", "cost": _r(totals["nocache"])},
            {"scenario": "Without claude-mem (est.)", "cost": _r(totals["cost"] - mem_total)},
        ],
        "by_model": sorted(({"model": k, **{p: _r(v[p]) for p in PARTS}, "calls": v["calls"], "total": _r(v["total"]),
                             "nocache": _r(v["nocache"]), "cache_savings": _r(v["nocache"] - v["total"]),
                             **{k: v[k] for k in CACHE_TOKENS}, "hit_rate_pct": _hit_rate(v)}
                            for k, v in by_model.items()), key=lambda r: -r["total"]),
        "by_agent": sorted(({"agent_type": k, "runs": len(v["runs"]), "calls": v["calls"], "models": sorted(v["models"]),
                             "cost": _r(v["cost"]), "advisor_cost": _r(v["advisor_cost"]), "on_main_model": _r(v["on_main"]),
                             "routing_savings": _r(v["routing_savings"]),
                             "isolation_savings_est": _r(v["isolation_savings"])}
                            for k, v in by_agent.items()), key=lambda r: -(r["cost"] or 0)),
        "isolation_runs": sorted(runs, key=lambda r: -(r["isolation_savings"] or 0))[:50],
        "sessions": sorted(({"session_id": k, **{f: _r(v[f]) if isinstance(v[f], float) else v[f] for f in v}}
                            for k, v in sessions.items()), key=lambda r: -r["last_ts"])[:100],
        "timeline": {"bucket_s": bucket_s, "points": [{"t": k, **{f: _r(x, 6) for f, x in v.items()}}
                                                      for k, v in sorted(timeline.items())]},
        "reconciliation": recon[:100],
        "reconciliation_totals": {"reported_usd": _r(rec_tot["reported"]), "computed_usd": _r(rec_tot["computed"]),
                                  "not_in_transcript_usd": _r(rec_tot["reported"] - rec_tot["computed"])},
    }
    return stamp(data, tones(data))
