"""Per-call context growth, cache busts and large uncached-token spikes, per thread (main session
or individual subagent run).

Definitions (per deduplicated API call, in transcript order):
  context   = input + cache_write + cache_read   (prompt size the model saw). A response with an advisor
              call has several `message` legs that the top-level usage sums, so this is the last leg;
              the bust test reads the first leg of the new call.
  uncached  = input + cache_write                (tokens not served from cache)
  cache bust: previous context >= 5k, this context is >= 50% of it (so not a /compact reset),
              but cache_read < 50% of the previous context -> the cached prefix was lost.
  spike:    uncached > SPIKE (default 10_000; override with ?spike=)
"""
from __future__ import annotations

from .transcript_index import PROMPT_FIELDS, prompt_leg
from ._status import stamp

MODULE = {"id": "context_health", "title": "Context Health", "order": 30}


def _analyze(msgs, spike):
    curve, prev = [], None
    busts = spikes = 0
    for m in sorted(msgs, key=lambda m: m["seq"]):
        if m["family"] == "synthetic" or m.get("advisor"):
            continue  # an advisor run is a separate model reading the transcript, not this thread's context
        end, start = prompt_leg(m), prompt_leg(m, first=True)
        ctx = sum(end[f] for f in PROMPT_FIELDS)
        start_ctx = sum(start[f] for f in PROMPT_FIELDS)
        unc = m["input_tokens"] + m["cache_creation_input_tokens"]
        bust = bool(prev and prev >= 5000 and start_ctx >= .5 * prev and start["cache_read_input_tokens"] < .5 * prev)
        sp = unc > spike
        busts += bust
        spikes += sp
        curve.append({"i": len(curve) + 1, "ts": m["ts"], "context": ctx, "cache_read": end["cache_read_input_tokens"],
                      "uncached": unc, "output": m["output_tokens"], "model": m["model"],
                      "tools": m["tools"], "bust": bust, "spike": sp})
        prev = ctx
    return curve, busts, spikes


def tones(data):
    t = data["totals"]
    return {
        "busts": None if not t["threads"] else "watch" if t["busts"] else "good",
        "spikes": "watch" if t["spikes"] else None,
    }


def collect(view, params):
    spike = int(params.get("spike") or 10_000)
    threads = {}
    for fs, ctx in view.thread_list():
        key = ctx["session_id"] + (":" + ctx["agent_id"] if ctx["agent_id"] else "")
        threads[key] = (fs, ctx)

    # group view messages by thread once
    grouped = {}
    for m in view.messages():
        key = m["session_id"] + (":" + m["agent_id"] if m["agent_id"] else "")
        grouped.setdefault(key, []).append(m)

    summary = []
    curves = {}
    for key, msgs in grouped.items():
        curve, busts, spikes = _analyze(msgs, spike)
        if not curve:
            continue
        curves[key] = curve
        ctx = threads[key][1]
        summary.append({"thread": key, "session_id": ctx["session_id"], "agent_type": ctx["agent_type"] or "main",
                        "project": ctx["project"], "calls": len(curve),
                        "peak_context": max(p["context"] for p in curve), "last_context": curve[-1]["context"],
                        "busts": busts, "spikes": spikes,
                        "uncached_total": sum(p["uncached"] for p in curve),
                        "last_ts": curve[-1]["ts"]})
    summary.sort(key=lambda r: -r["last_ts"])

    sel = params.get("thread")
    if sel not in curves:
        mains = [s for s in summary if s["agent_type"] == "main"]
        sel = (mains or summary or [{"thread": None}])[0]["thread"]
    data = {
        "spike_threshold": spike,
        "totals": {"threads": len(summary), "busts": sum(s["busts"] for s in summary),
                   "spikes": sum(s["spikes"] for s in summary)},
        "threads": summary[:200],
        "selected": sel,
        "curve": curves.get(sel, []),
    }
    return stamp(data, tones(data))
