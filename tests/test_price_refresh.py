import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin" / "dashboard"))

import server  # noqa: E402
from collectors import _price_refresh as pr, _pricing  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402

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

    def test_saved_file_with_bad_values_falls_back(self):
        def opus(d):
            return d["models"]["claude-opus-5-5"]
        edits = {
            "missing rate": lambda d: opus(d).pop("output"),
            "text rate": lambda d: opus(d).update(input="4"),
            "zero rate": lambda d: opus(d).update(input=0),
            "null model": lambda d: d["models"].update({"claude-opus-5-5": None}),
            "text fast multiplier": lambda d: opus(d).update(fast_multiplier="2"),
            "tier without threshold": lambda d: d["models"]["claude-haiku-5-5"]["long_context"].pop("threshold"),
            "geo multipliers list": lambda d: d.update(inference_geo_multipliers=[1.1]),
            "text web search price": lambda d: d.update(web_search_per_1k="10"),
        }
        for name, edit in edits.items():
            data = json.loads(BUNDLED.read_text())
            data["_fetched"] = "2999-01-01"
            edit(data)
            self.save("x", json.dumps(data))
            os.utime(self.saved, ns=(len(name), len(name) + hash(name) % 10**9))  # force a reload
            self.assertEqual(_pricing.active_file(), BUNDLED, name)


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


class RefreshTests(SavedFileCase):
    def test_saves_and_applies_without_restart(self):
        self.assertFalse(self.saved.parent.exists())
        page = PAGE.replace("$0.10 / MTok<sup>2</sup> | $10 / MTok", "$0.10 / MTok<sup>2</sup> | $9 / MTok")
        with mock.patch.object(pr, "fetch", return_value=page):
            report = pr.refresh(today="2999-01-01")
        self.assertEqual(report["file"], str(self.saved))
        self.assertEqual(report["fetched"], "2999-01-01")
        self.assertEqual(_pricing.table()["models"]["claude-sonnet-5-5"]["output"], 9)

    def test_network_error_leaves_saved_file_alone(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            with self.assertRaisesRegex(pr.RefreshError, "offline"):
                pr.refresh()
        self.assertFalse(self.saved.exists())

    def test_unwritable_target_is_reported(self):
        self.saved.parent.write_text("a file where the folder should be")
        with mock.patch.object(pr, "fetch", return_value=PAGE):
            with self.assertRaisesRegex(pr.RefreshError, "could not save"):
                pr.refresh(today="2999-01-01")

    def test_second_refresh_is_refused_while_one_runs(self):
        def nested():
            with self.assertRaisesRegex(pr.RefreshError, "already running"):
                pr.refresh()
            return PAGE
        with mock.patch.object(pr, "fetch", side_effect=nested):
            pr.refresh(today="2999-01-01")


class EndpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(server, "INDEX", TranscriptIndex(tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        server._cache["stale"] = 1
        self.addCleanup(server._cache.clear)

    def post(self, path="/api/pricing/refresh", ctype="application/json"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_port}{path}", data=b"{}",
                                     headers={"Content-Type": ctype}, method="POST")
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with direct.open(req, timeout=5) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.load(e)

    def test_refresh_returns_report_and_drops_cached_results(self):
        with mock.patch.object(pr, "refresh", return_value={"changes": []}):
            self.assertEqual(self.post(), (200, {"changes": []}))
        self.assertEqual(server._cache, {})

    def test_other_content_types_cannot_trigger_it(self):
        with mock.patch.object(pr, "refresh") as refresh:
            self.assertEqual(self.post(ctype="text/plain")[0], 415)
        refresh.assert_not_called()

    def test_refresh_error_is_reported(self):
        with mock.patch.object(pr, "refresh", side_effect=pr.RefreshError("nope")):
            self.assertEqual(self.post(), (502, {"error": "nope"}))
        self.assertEqual(server._cache, {"stale": 1})

    def test_unknown_post_path(self):
        self.assertEqual(self.post(path="/api/other")[0], 404)


class TabDataTests(SavedFileCase):
    def test_cost_tab_names_the_price_file_in_use(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(server, "INDEX", TranscriptIndex(tmp)):
            server._cache.clear()
            self.assertEqual(server.run_collector("cost_savings", {})["pricing"]["file"], str(BUNDLED))
            server._cache.clear()
