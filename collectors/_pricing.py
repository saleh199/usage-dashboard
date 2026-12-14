"""Price one deduplicated API call from pricing.json (shared helper, not a collector).

price(msg)                -> cost breakdown in USD for the call as it ran
price(msg, model=other)   -> what the same tokens would have cost on another model
price(msg, cache=False)   -> what the call would have cost with no prompt caching
                             (every prompt token billed at the base input rate)
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

PRICING_FILE = Path(__file__).resolve().parent.parent / "pricing.json"
_lock = threading.Lock()
_state = {"mtime": None, "data": None}


def table() -> dict:
    """pricing.json contents; reloaded whenever the file's mtime changes."""
    with _lock:
        mtime = PRICING_FILE.stat().st_mtime
        if _state["mtime"] != mtime:
            _state["data"] = json.loads(PRICING_FILE.read_text())
            _state["mtime"] = mtime
        return _state["data"]


def rates_for(model: str | None):
    """Longest-prefix match on the model id; None if the model is unknown or synthetic."""
    if not model:
        return None
    models = table()["models"]
    best = None
    for key in models:
        if model.startswith(key) and (best is None or len(key) > len(best)):
            best = key
    return (best, models[best]) if best else None


def unit_rates(m: dict, model: str | None = None):
    """USD per token for each token type of call `m`, after its long-context tier, fast mode and
    inference_geo, i.e. exactly what price() charges per token. None for unknown models."""
    hit = rates_for(model or m.get("model"))
    if not hit:
        return None
    _, r = hit
    lc = r.get("long_context")
    if lc and m["input_tokens"] + m["cache_creation_input_tokens"] + m["cache_read_input_tokens"] > lc["threshold"]:
        r = {**r, **{k: v for k, v in lc.items() if k != "threshold"}}
    mult = r.get("fast_multiplier", 1.0) if m.get("speed") == "fast" else 1.0
    mult *= table().get("inference_geo_multipliers", {}).get(m.get("inference_geo") or "", 1.0)
    return {k: r[k] * mult / 1e6 for k in ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")}


def price(m: dict, model: str | None = None, cache: bool = True):
    """Cost breakdown for one call. `m` needs the four usage fields plus the optional
    cache_write_5m / cache_write_1h / speed / inference_geo / web_search_requests keys."""
    hit = rates_for(model or m.get("model"))
    if not hit:
        return None
    key = hit[0]
    t = table()
    u = unit_rates(m, model)
    inp, cw, cr, out = (m["input_tokens"], m["cache_creation_input_tokens"],
                        m["cache_read_input_tokens"], m["output_tokens"])
    cw1h = m.get("cache_write_1h") or 0
    cw5m = m.get("cache_write_5m") or 0
    if cw5m + cw1h < cw:  # TTL split missing or partial: bill the remainder at the default TTL
        rest = cw - cw5m - cw1h
        if t.get("default_cache_write_ttl") == "1h":
            cw1h += rest
        else:
            cw5m += rest
    if cache:
        parts = {"input": inp * u["input"], "cache_write_5m": cw5m * u["cache_write_5m"],
                 "cache_write_1h": cw1h * u["cache_write_1h"], "cache_read": cr * u["cache_read"]}
    else:
        parts = {"input": (inp + cw + cr) * u["input"], "cache_write_5m": 0.0, "cache_write_1h": 0.0,
                 "cache_read": 0.0}
    parts["output"] = out * u["output"]
    parts["web_search"] = (m.get("web_search_requests") or 0) * t.get("web_search_per_1k", 0) / 1000
    parts["total"] = sum(parts.values())
    parts["priced_as"] = key
    return parts
