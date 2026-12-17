"""Model routing: tokens per model family, cache hit %, main vs subagent split, and whether each
subagent ran on the model its definition asked for (~/.claude/agents/*.md frontmatter `model:`), as
recorded at launch in the run's meta.json, so editing a definition doesn't flag earlier runs."""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from pathlib import Path

from .transcript_index import USAGE_FIELDS, model_family
from ._status import stamp

PLUGIN_ROOT = Path(__file__).resolve().parents[2]  # the dashboard ships inside the plugin

MODULE = {"id": "model_routing", "title": "Model Routing", "order": 10}

SHORT = {"input_tokens": "input", "cache_creation_input_tokens": "cache_write",
         "cache_read_input_tokens": "cache_read", "output_tokens": "output"}


def agent_definitions() -> dict:
    """name -> {"model": alias, "family": ..., "path": ...} from user, extra and this plugin's agent dirs."""
    dirs = [Path.home() / ".claude" / "agents"]
    dirs += [Path(p) for p in os.environ.get("CLAUDE_AGENT_DIRS", "").split(os.pathsep) if p]
    plugin = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())["name"]
    defs = {}
    for d, prefix in [(d, "") for d in dirs] + [(PLUGIN_ROOT / "agents", plugin + ":")]:
        for f in sorted(d.glob("*.md")) if d.is_dir() else []:
            text = f.read_text(errors="replace")
            fm = re.match(r"^---\n(.*?)\n---", text, re.S)
            if not fm:
                continue
            kv = dict(re.findall(r"^(\w[\w-]*):\s*(.*?)\s*$", fm.group(1), re.M))
            name = kv.get("name") or f.stem
            alias = kv.get("model") or "inherit"
            defs[prefix + name] = {"model": alias, "family": None if alias == "inherit" else model_family(alias),
                          "path": str(f)}
    return defs


def _blank():
    return {**{s: 0 for s in SHORT.values()}, "calls": 0, "cost": 0.0}


def _add(bucket, m):
    for f, s in SHORT.items():
        bucket[s] += m[f]
    bucket["calls"] += 1
    bucket["cost"] += (m.get("cost") or {}).get("total", 0.0)


def _finish(b):
    prompt = b["input"] + b["cache_write"] + b["cache_read"]
    b["total"] = prompt + b["output"]
    b["cache_hit_pct"] = round(100 * b["cache_read"] / prompt, 1) if prompt else None
    b["cost"] = round(b["cost"], 4)
    return b


def tones(data):
    fams = data["families"].values()
    prompt = sum(f["input"] + f["cache_write"] + f["cache_read"] for f in fams)
    hit = 100 * sum(f["cache_read"] for f in fams) / prompt if prompt else None
    mismatch = any(a["status"] == "mismatch" for a in data["agents"])
    return {
        "cache": None if hit is None else "good" if hit >= 80 else "watch" if hit >= 50 else "bad",
        "mismatch": "bad" if mismatch else "good" if any(a["calls"] for a in data["agents"]) else None,
    }


def collect(view, params):
    by_family = defaultdict(_blank)
    split = {"main": _blank(), "subagent": _blank()}
    by_agent = defaultdict(lambda: {**_blank(), "runs": set(), "families": defaultdict(int)})
    advisor = defaultdict(float)  # agent type -> cost of advisor calls made inside its runs
    runs = {}
    hourly = defaultdict(lambda: defaultdict(int))
    span = 0
    msgs = list(view.messages())
    if msgs:
        span = max(m["ts"] for m in msgs) - min(m["ts"] for m in msgs)
    bucket_s = 3600 if span <= 3 * 86400 else 86400

    for m in msgs:
        if m["family"] == "synthetic":
            continue
        _add(by_family[m["family"]], m)
        _add(split["subagent" if m["is_subagent"] else "main"], m)
        tok = sum(m[f] for f in USAGE_FIELDS)
        hourly[int(m["ts"] // bucket_s * bucket_s)][m["family"]] += tok
        if m["is_subagent"] and m.get("advisor"):
            advisor[m["agent_type"] or "unknown"] += (m.get("cost") or {}).get("total", 0.0)
        elif m["is_subagent"]:  # the advisor's model is not a routing choice, so it stays out of these
            a = by_agent[m["agent_type"] or "unknown"]
            _add(a, m)
            a["runs"].add(m["agent_id"])
            a["families"][m["family"]] += 1
            r = runs.setdefault(m["agent_id"], {
                "agent_id": m["agent_id"], "agent_type": m["agent_type"], "session_id": m["session_id"],
                "project": m["project"], "first_ts": m["ts"], "families": set(), "tokens": 0, "calls": 0, "cost": 0.0,
                "launch_model": m["launch_model"]})
            r["families"].add(m["family"])
            r["tokens"] += tok
            r["cost"] = round(r["cost"] + (m.get("cost") or {}).get("total", 0.0), 5)
            r["calls"] += 1
            r["first_ts"] = min(r["first_ts"], m["ts"])

    defs = agent_definitions()
    bundled = {n.split(":", 1)[1]: d for n, d in defs.items() if ":" in n}
    agents = []
    for name in sorted(set(by_agent) | set(defs) | set(advisor)):
        a = by_agent.get(name) or {**_blank(), "runs": set(), "families": {}}
        # Runs from before the plugin carry bare names; judge those against the bundled definition.
        d = defs.get(name) or bundled.get(name, {})
        expected = d.get("family")
        observed = sorted(a["families"])
        if not a["calls"] and not advisor.get(name):
            status = "unused"
        elif expected is None:
            status = "inherit"
        else:
            off = any(r["families"] != {model_family(r["launch_model"]) if r["launch_model"] else expected}
                      for r in runs.values() if (r["agent_type"] or "unknown") == name)
            status = "mismatch" if off else "ok"
        agents.append({**_finish({k: v for k, v in a.items() if k not in ("runs", "families")}),
                       "agent_type": name, "advisor_cost": round(advisor.get(name, 0.0), 5), "runs": len(a["runs"]), "observed_models": observed,
                       "expected_model": d.get("model"), "defined": name in defs, "status": status})

    sub_total = _finish(split["subagent"])["total"]
    _finish(split["main"])
    data = {
        "families": {k: _finish(v) for k, v in sorted(by_family.items())},
        "split": split,
        "offload_pct": round(100 * sub_total / (sub_total + split["main"]["total"]), 1)
        if (sub_total or split["main"]["total"]) else None,
        "agents": agents,
        "recent_runs": sorted(({**r, "families": sorted(r["families"])} for r in runs.values()),
                              key=lambda r: -r["first_ts"])[:50],
        "timeline": {"bucket_s": bucket_s,
                     "points": [{"t": t, **v} for t, v in sorted(hourly.items())]},
    }
    return stamp(data, tones(data))
