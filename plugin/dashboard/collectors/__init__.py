"""Collector registry.

A collector is any module in this package (except transcript_index) that defines:

    MODULE = {"id": "my_module", "title": "My Tab", "order": 50}   # id defaults to module name
    def collect(view, params) -> dict: ...                             # must be JSON-serializable

`view` is a filtered transcript_index.View (range/project/model/session already applied);
`params` is the raw query-string dict for module-specific options.

Modules are discovered automatically, so adding a file here is enough to get an API endpoint
(/api/m/<id>) and a tab in the UI.  Add public/tabs/<id>.js for a custom renderer; otherwise the
UI falls back to a generic renderer for the returned JSON.
"""
from __future__ import annotations

import importlib
import pkgutil
import traceback

SKIP = {"transcript_index"}


def discover() -> dict:
    registry = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name in SKIP or info.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module(f"{__name__}.{info.name}")
        except Exception:  # a broken collector must not take the server down
            traceback.print_exc()
            continue
        if not callable(getattr(mod, "collect", None)):
            continue
        meta = {"id": info.name, "title": info.name.replace("_", " ").title(), "order": 100,
                **getattr(mod, "MODULE", {})}
        meta["collect"] = mod.collect
        registry[meta["id"]] = meta
    return dict(sorted(registry.items(), key=lambda kv: (kv[1]["order"], kv[0])))


REGISTRY = discover()
