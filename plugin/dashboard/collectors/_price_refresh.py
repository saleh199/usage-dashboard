"""Rates from Anthropic's pricing page, in pricing.json shape (helper, not a collector).

Anything unexpected raises RefreshError: a half-read page must never change cost figures.
"""
from __future__ import annotations

import copy
import datetime
import http.client
import json
import os
import re
import tempfile
import threading
import urllib.request

from . import _pricing

URL = "https://platform.claude.com/docs/en/about-claude/pricing.md"
TIMEOUT_S = 15
MAX_BYTES = 2_000_000
_running = threading.Lock()

MIN_MODELS = 10
COLUMNS = ("base input", "5m", "1h", "cache hits", "output")
RATES = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")


class RefreshError(Exception):
    """The message is shown to the user."""


def _tables(md: str, heading: str):
    """Table rows (lists of cells) between `heading` and the next heading."""
    lines = md.splitlines()
    if heading not in lines:
        raise RefreshError(f"the pricing page has no '{heading.lstrip('# ')}' section")
    rows = []
    for line in lines[lines.index(heading) + 1:]:
        if line.startswith("#"):
            break
        if line.startswith("|") and not set(line) <= set("|:- "):
            rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows


def _model_id(label: str) -> str:
    hit = re.match(r"Claude ([A-Za-z]+) (\d+(?:\.\d+)?)", label)
    if not hit:
        raise RefreshError(f"unrecognised model name: {label[:60]}")
    return f"claude-{hit[1].lower()}-{hit[2].replace('.', '-')}"


def _usd(cell: str):
    hit = re.search(r"\$(\d+(?:\.\d+)?)", cell)
    if not hit:
        raise RefreshError(f"unrecognised price: {cell[:60]}")
    value = float(hit[1])
    return int(value) if value.is_integer() else value


def _check(model: str, r: dict) -> None:
    if any(r[k] <= 0 for k in RATES):
        raise RefreshError(f"{model}: a rate is zero")
    if r["cache_read"] > r["input"]:
        raise RefreshError(f"{model}: cache reads cost more than input")
    for key, factor in (("cache_write_5m", 1.25), ("cache_write_1h", 2)):
        if abs(r[key] - factor * r["input"]) > 1e-6:
            raise RefreshError(f"{model}: {key} is not {factor}x input")


def parse(md: str) -> dict:
    """{model id: rates} from the page's markdown."""
    rows = _tables(md, "## Model pricing")
    header = [c.lower() for c in rows[0][1:]] if rows else []
    if len(header) != len(COLUMNS) or not all(want in got for want, got in zip(COLUMNS, header)):
        raise RefreshError("the pricing table's columns changed")

    models, tiers = {}, {}
    for row in rows[1:]:
        if len(row) != len(COLUMNS) + 1:
            raise RefreshError("a pricing table row is incomplete")
        model = _model_id(row[0])
        rates = {k: _usd(c) for k, c in zip(RATES, row[1:])}
        _check(model, rates)
        over = re.search(r"prompts over ([\d,]+) tokens", row[0])
        if over:
            tiers[model] = {"threshold": int(over[1].replace(",", "")), **rates}
        elif model in models:
            raise RefreshError(f"{model} is listed twice")
        else:
            models[model] = rates
    for model, tier in tiers.items():
        if model not in models:
            raise RefreshError(f"{model} has a long-context price but no base price")
        models[model]["long_context"] = tier
    if len(models) < MIN_MODELS:
        raise RefreshError(f"only {len(models)} models found on the pricing page")

    fast = _tables(md, "### Fast mode pricing")[1:]  # first row is the header
    if not fast:
        raise RefreshError("the fast mode table is missing")
    for row in fast:
        model = _model_id(row[0])
        if model not in models or len(row) != 3:
            raise RefreshError(f"fast mode row does not match a model: {row[0][:60]}")
        base = models[model]
        mult = _usd(row[1]) / base["input"]
        if mult <= 0 or abs(_usd(row[2]) / base["output"] - mult) > 1e-6:
            raise RefreshError(f"{model}: fast mode input and output multipliers differ")
        base["fast_multiplier"] = int(mult) if mult.is_integer() else mult
    return models


def merge(current: dict, parsed: dict, today: str):
    """(new price table, what changed). Models the page no longer lists are kept: old transcripts need them."""
    new = copy.deepcopy(current)
    changes, added = [], []
    for model, rates in parsed.items():
        old = current["models"].get(model)
        if old is None:
            added.append(model)
            new["models"][model] = copy.deepcopy(rates)
            continue
        merged = {**old, **rates}
        if "long_context" not in rates:
            merged.pop("long_context", None)
        new["models"][model] = merged
        changes += [{"model": model, "field": f, "old": old.get(f), "new": merged.get(f)}
                    for f in {**old, **merged} if old.get(f) != merged.get(f)]
    new["_fetched"] = today
    unlisted = [m for m in current["models"] if m not in parsed]
    return new, {"changes": changes, "added": added, "unlisted": unlisted}


def fetch() -> str:
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "usage-saver-dashboard"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            body = r.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise RefreshError("the pricing page is unexpectedly large")
        return body.decode("utf-8")
    except (OSError, UnicodeDecodeError, http.client.HTTPException) as e:
        raise RefreshError(f"could not download the pricing page: {e}") from e


def _save(data: dict, path) -> None:
    """Write beside the target, then rename, so a reload never reads half a file."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
        raise RefreshError(f"could not save {path}: {e}") from e


def refresh(today: str | None = None) -> dict:
    """Download, check, merge and save; returns what changed."""
    if not _running.acquire(blocking=False):
        raise RefreshError("a refresh is already running")
    try:
        parsed = parse(fetch())
        today = today or datetime.date.today().isoformat()
        new, report = merge(_pricing.table(), parsed, today)
        path = _pricing.override_path()
        _save(new, path)
        return {**report, "fetched": today, "file": str(path)}
    finally:
        _running.release()
