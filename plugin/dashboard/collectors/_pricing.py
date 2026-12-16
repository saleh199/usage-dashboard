"""Price one deduplicated API call from pricing.json (shared helper, not a collector).

price(msg)                -> cost breakdown in USD for the call as it ran
price(msg, model=other)   -> what the same tokens would have cost on another model
price(msg, cache=False)   -> what the call would have cost with no prompt caching
                             (every prompt token billed at the base input rate)
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

PRICING_FILE = Path(__file__).resolve().parent.parent / "pricing.json"
_lock = threading.Lock()
_state = {"key": None, "data": None, "file": PRICING_FILE}


def override_path() -> Path:
    """Where a refresh saves prices: outside the plugin cache, so a plugin update keeps it."""
    return Path(os.environ.get("USAGE_SAVER_PRICING")
                or Path.home() / ".claude" / "usage-saver" / "pricing.json")


def _mtime(path: Path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


RATES = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")


def _number(v) -> bool:
    return isinstance(v, (int, float)) and v > 0


def _usable(t) -> bool:
    """Whether every value price() reads is there with the right type: a saved file may be hand-edited."""
    try:
        for r in t["models"].values():
            tier = r.get("long_context")
            if tier is not None and not all(_number(tier[k]) for k in ("threshold", *RATES)):
                return False
            if not all(_number(r[k]) for k in RATES) or not _number(r.get("fast_multiplier", 1)):
                return False
        return (isinstance(t["_fetched"], str) and _number(t.get("web_search_per_1k", 1))
                and all(_number(v) for v in t.get("inference_geo_multipliers", {}).values()))
    except (LookupError, TypeError, AttributeError):
        return False


def _load() -> None:
    """The saved file wins when its _fetched date is at least the bundled one's; a broken one is ignored."""
    saved = override_path()
    key = (str(saved), _mtime(saved), _mtime(PRICING_FILE))
    if _state["key"] == key:
        return
    data, file = json.loads(PRICING_FILE.read_text()), PRICING_FILE
    try:
        own = json.loads(saved.read_text())
        if _usable(own) and own["_fetched"] >= data.get("_fetched", ""):
            data, file = own, saved
    except (OSError, ValueError):
        pass
    _state.update(key=key, data=data, file=file)


def table() -> dict:
    """The price table in use; reloaded whenever either file changes."""
    with _lock:
        _load()
        return _state["data"]


def active_file() -> Path:
    with _lock:
        _load()
        return _state["file"]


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
