import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "dashboard"))

from collectors import REGISTRY, advisor, claude_mem, tool_and_hooks  # noqa: E402
from collectors._status import stamp  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402


class StatusTests(unittest.TestCase):
    def test_worst_tone_wins(self):
        self.assertEqual(stamp({}, {"a": "good", "b": "bad", "c": "watch"})["status"], "bad")
        self.assertIsNone(stamp({}, {"a": None})["status"])

    def test_empty_range_has_no_mark(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"CLAUDE_MEM_DB": f"{tmp}/none.db"}):
            ix = TranscriptIndex(Path(tmp), min_refresh_interval=0)
            ix.refresh(force=True)
            for mid in ("advisor", "tool_and_hooks", "model_routing", "context_health", "cost_savings"):
                self.assertIsNone(REGISTRY[mid]["collect"](ix.view(), {})["status"], mid)

    def test_thresholds(self):
        def adv(share, failed=0):
            return advisor.tones({"summary": {"calls": 1, "share_pct": share, "errors": failed, "stale_unanswered": 0}})
        self.assertEqual([adv(9.9)["share"], adv(10)["share"], adv(25)["share"]], ["good", "watch", "bad"])
        self.assertEqual(adv(1, failed=1)["failed"], "bad")

        def err(pct):
            return tool_and_hooks.tones({"summary": {"error_pct": pct, "loops": 0, "repeat_waste": 0}})["errors"]
        self.assertEqual([err(3), err(3.1), err(10.1)], ["good", "watch", "bad"])

    def test_in_flight_advisor_call_is_not_failed(self):
        data = {"summary": {"calls": 1, "share_pct": 1, "errors": 0, "unanswered": 1, "stale_unanswered": 0}}
        self.assertIsNone(advisor.tones(data)["failed"])

    def test_missing_observer_health_has_no_mark(self):
        for health in (None, [], "x"):
            self.assertIsNone(claude_mem.tones({"installed": True, "health": health})["observer"])

    def test_claude_mem_with_nothing_in_range_has_no_mark(self):
        data = {"installed": True, "health": {}, "summary": {"hook_runs": 0, "injections": 0, "observer_cost": 0.0}}
        self.assertIsNone(claude_mem.tones(data)["observer"])
        data["summary"]["hook_runs"] = 1
        self.assertEqual(claude_mem.tones(data)["observer"], "good")


if __name__ == "__main__":
    unittest.main()
