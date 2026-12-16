"""Tab health: each collector names a tone per rule, and the tab shows the worst one."""
from __future__ import annotations

WORST_FIRST = ("bad", "watch", "good")


def stamp(data: dict, tones: dict) -> dict:
    data["tones"] = tones
    data["status"] = next((t for t in WORST_FIRST if t in tones.values()), None)
    return data
