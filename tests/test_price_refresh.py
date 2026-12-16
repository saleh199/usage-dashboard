import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors import _price_refresh as pr, _pricing  # noqa: E402

BUNDLED = _pricing.PRICING_FILE
PAGE = (Path(__file__).parent / "fixtures" / "pricing_page.md").read_text()


class SavedFileCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.saved = Path(tmp.name) / "usage-saver" / "pricing.json"
        p = mock.patch.dict(os.environ, {"USAGE_SAVER_PRICING": str(self.saved)})
        p.start()
        self.addCleanup(p.stop)


class ActiveFileTests(SavedFileCase):
    def save(self, fetched, text=None):
        data = json.loads(BUNDLED.read_text())
        data["_fetched"] = fetched
        data["models"]["claude-opus-5-5"]["output"] = 99
        self.saved.parent.mkdir(parents=True, exist_ok=True)
        self.saved.write_text(text if text is not None else json.dumps(data))

    def output_rate(self):
        return _pricing.table()["models"]["claude-opus-5-5"]["output"]

    def test_no_saved_file_uses_bundled(self):
        self.assertEqual((_pricing.active_file(), self.output_rate()), (BUNDLED, 20))

    def test_newer_saved_file_wins(self):
        self.save("2999-01-01")
        self.assertEqual((_pricing.active_file(), self.output_rate()), (self.saved, 99))

    def test_same_date_saved_file_wins(self):
        self.save(json.loads(BUNDLED.read_text())["_fetched"])
        self.assertEqual(self.output_rate(), 99)

    def test_older_saved_file_loses(self):
        self.save("2000-01-01")
        self.assertEqual(self.output_rate(), 20)

    def test_corrupt_saved_file_falls_back(self):
        for text in ("{not json", "[]", '{"_fetched": "2999-01-01"}'):
            self.save("x", text)
            self.assertEqual(self.output_rate(), 20, text)


class ParseTests(unittest.TestCase):
    def test_reproduces_bundled_rates(self):
        bundled = json.loads(BUNDLED.read_text())["models"]
        parsed = pr.parse(PAGE)
        self.assertEqual(set(bundled) - set(parsed), set())
        for model, rates in bundled.items():
            self.assertEqual(parsed[model], rates, model)
        self.assertIn("claude-opus-4-1", parsed)

    def assertRejected(self, md):
        self.assertNotEqual(md, PAGE)  # the substitution must have applied
        with self.assertRaises(pr.RefreshError):
            pr.parse(md)

    def test_rejects_pages_it_cannot_trust(self):
        self.assertRejected("<html><body>Sign in to the Wi-Fi</body></html>")
        self.assertRejected(PAGE.replace("Base input tokens", "Batch tokens"))     # columns changed
        self.assertRejected(PAGE.replace("### Fast mode pricing", "### Speed"))    # no fast table
        self.assertRejected(PAGE.replace("| Claude Opus 5.5 | $8 USD", "| Claude Opus 9 | $8 USD"))  # unknown fast model
        self.assertRejected(PAGE.replace("$80 USD", "$90 USD", 1))                 # fast input/output ratios differ
        self.assertRejected(PAGE.replace("$5 / MTok | $8 / MTok", "$7 / MTok | $8 / MTok", 1))  # not 1.25x
        self.assertRejected(PAGE.replace("$0.20 / MTok<sup>2</sup>", "$0 / MTok"))  # zero rate

    def test_rejects_a_short_table(self):
        lines = PAGE.splitlines()
        rows = [l for l in lines if l.startswith("| Claude ") and l.count("|") == 7]
        self.assertRejected("\n".join(l for l in lines if l not in rows[5:]))


class MergeTests(unittest.TestCase):
    def test_reports_changes_and_keeps_the_rest(self):
        cur = json.loads(BUNDLED.read_text())
        cur["models"]["claude-old-1"] = dict(cur["models"]["claude-haiku-4-5"])
        parsed = pr.parse(PAGE)
        parsed["claude-opus-5-5"] = {**parsed["claude-opus-5-5"], "output": 18}
        new, report = pr.merge(cur, parsed, "2027-01-02")
        self.assertIn({"model": "claude-opus-5-5", "field": "output", "old": 20, "new": 18}, report["changes"])
        self.assertEqual(report["unlisted"], ["claude-old-1"])
        self.assertIn("claude-opus-4-1", report["added"])
        self.assertIn("claude-old-1", new["models"])
        self.assertEqual(new["_fetched"], "2027-01-02")
        for key in ("web_search_per_1k", "inference_geo_multipliers", "default_cache_write_ttl", "_notes"):
            self.assertEqual(new[key], cur[key])
        self.assertEqual(cur["models"]["claude-opus-5-5"]["output"], 20)  # input not mutated
