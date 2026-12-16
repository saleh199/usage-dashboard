"""Cost & savings tests. Run: python3 -m unittest discover -s tests -v"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin" / "dashboard"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from collectors import REGISTRY  # noqa: E402
from collectors._pricing import price  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402
from test_transcript_index import SID, assistant, ts, usage, write  # noqa: E402


def call(model, i, cw, cr, o, cw1h=0, cw5m=0, **kw):
    return {"model": model, "input_tokens": i, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr,
            "output_tokens": o, "cache_write_1h": cw1h, "cache_write_5m": cw5m, **kw}


class PricingTests(unittest.TestCase):
    def test_matches_claude_code_reported_cost(self):
        # Token totals and costUSD copied from a real cost-state record (Opus 5.5, 1h cache writes).
        c = price(call("claude-opus-5-5", 1659, 48228, 955999, 5733, cw1h=48228))
        self.assertAlmostEqual(c["total"], 0.6983197999999999, places=9)
        h = price(call("claude-haiku-5-5", 1205, 0, 0, 19))
        self.assertAlmostEqual(h["total"], 0.00013, places=9)

    def test_ttl_split_and_default(self):
        c = price(call("claude-opus-5-5", 0, 1_000_000, 0, 0, cw1h=400_000, cw5m=600_000))
        self.assertAlmostEqual(c["cache_write_1h"], 3.2)   # 0.4M x $8
        self.assertAlmostEqual(c["cache_write_5m"], 3.0)   # 0.6M x $5
        c = price(call("claude-opus-5-5", 0, 1_000_000, 0, 0))  # no split -> default 5m
        self.assertAlmostEqual(c["cache_write_5m"], 5.0)

    def test_haiku_long_context_tier(self):
        short = price(call("claude-haiku-5-5", 100_000, 0, 0, 1_000_000))
        long_ = price(call("claude-haiku-5-5", 100_001, 0, 0, 1_000_000))
        self.assertAlmostEqual(short["output"], 0.50)
        self.assertAlmostEqual(long_["output"], 2.50)
        self.assertAlmostEqual(price(call("claude-haiku-5-5", 0, 0, 1_000_000, 0))["cache_read"], 0.05)  # >100K prompt

    def test_modifiers_and_matching(self):
        base = price(call("claude-opus-5-5", 1_000_000, 0, 0, 0))["total"]
        self.assertAlmostEqual(price(call("claude-opus-5-5", 1_000_000, 0, 0, 0, speed="fast"))["total"], 2 * base)
        self.assertAlmostEqual(price(call("claude-opus-5-5", 1_000_000, 0, 0, 0, inference_geo="us"))["total"], 1.1 * base)
        self.assertAlmostEqual(price(call("claude-opus-5-5", 0, 0, 0, 0, web_search_requests=3))["total"], 0.03)
        self.assertEqual(price(call("claude-opus-5-5[1m]", 1, 0, 0, 0))["priced_as"], "claude-opus-5-5")
        self.assertEqual(price(call("claude-opus-5", 1, 0, 0, 0))["priced_as"], "claude-opus-5")
        self.assertIsNone(price(call("<synthetic>", 1, 0, 0, 0)))

    def test_no_cache_counterfactual(self):
        c = price(call("claude-opus-5-5", 10, 1_000_000, 9_000_000, 0, cw1h=1_000_000), cache=False)
        self.assertAlmostEqual(c["total"], 10_000_010 * 4 / 1e6)


class CostCollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        proj = root / "-tmp-proj"
        main = proj / f"{SID}.jsonl"
        write(main, [
            assistant("m1", 0, "claude-opus-5-5", [], usage(0, 0, 100_000, 1_000)),
            assistant("m2", 200, "claude-opus-5-5", [], usage(0, 0, 110_000, 1_000)),
            assistant("m3", 300, "claude-opus-5-5", [], usage(0, 0, 120_000, 1_000)),
            {"type": "cost-state", "startTime": 1, "totalCostUSD": 0.01, "modelUsage": {}},
            {"type": "cost-state", "startTime": 1, "totalCostUSD": 0.2, "modelUsage": {}},  # cumulative: keep max
        ])
        sub = proj / SID / "subagents" / "agent-x1.jsonl"
        write(sub, [assistant("s1", 100, "claude-haiku-5-5", [], usage(1_000, 0, 0, 2_000), agent=True)])
        (sub.parent / "agent-x1.meta.json").write_text(json.dumps({"agentType": "test-runner"}))
        self.ix = TranscriptIndex(root, min_refresh_interval=0)
        self.ix.refresh(force=True)
        self.out = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})

    def tearDown(self):
        self.tmp.cleanup()

    def test_routing_savings(self):
        a = self.out["by_agent"][0]
        self.assertEqual(a["agent_type"], "test-runner")
        self.assertAlmostEqual(a["cost"], (1000 * 0.10 + 2000 * 0.50) / 1e6, places=6)
        self.assertAlmostEqual(a["on_main_model"], (1000 * 4 + 2000 * 20) / 1e6, places=6)

    def test_isolation_estimate_counts_later_main_calls(self):
        run = self.out["isolation_runs"][0]
        self.assertEqual(run["later_main_calls"], 2)  # m2, m3 happen after the subagent
        self.assertEqual(run["kept_tokens"], 2000)     # no tool results, 2000 output tokens
        # 2000 tokens x (one 5m write $5 + 2 reads x $0.20) / 1M  (fixture has no 1h writes)
        self.assertAlmostEqual(run["isolation_savings"], 2000 * (5 + 2 * 0.2) / 1e6, places=6)

    def test_reconciliation_uses_max_of_cumulative_cost_state(self):
        r = self.out["reconciliation"][0]
        self.assertEqual(r["reported_usd"], 0.2)
        self.assertAlmostEqual(r["computed_usd"], (330_000 * 0.2 + 3_000 * 20) / 1e6, places=4)

    def test_cache_token_counts_and_hit_rate(self):
        # main: 330k read; subagent: 1k plain input. No claude-mem rows.
        with mock.patch("collectors.cost_savings.observer_calls", return_value=[]):
            out = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})
        c = out["cache_tokens"]
        self.assertEqual((c["read"], c["write_5m"], c["write_1h"], c["input"]), (330_000, 0, 0, 1_000))
        self.assertEqual(c["hit_rate_pct"], 99.7)
        models = {m["model"]: m for m in out["by_model"]}
        self.assertEqual(models["claude-opus-5-5"]["cache_read_tokens"], 330_000)
        self.assertEqual(models["claude-opus-5-5"]["hit_rate_pct"], 100.0)
        self.assertEqual(models["claude-haiku-5-5"]["hit_rate_pct"], 0.0)

    def test_cache_tokens_split_writes_and_include_observer_rows(self):
        u = call("claude-opus-5-5", 100, 1_000, 2_000, 0, cw1h=600)  # 400 unsplit -> default 5m
        row = {"ts": 1, "model": u["model"], "family": "opus", "usage": u, "cost": price(u),
               "nocache": price(u, cache=False)["total"], "calls": 3, "content_session_id": None}
        with mock.patch("collectors.cost_savings.observer_calls", return_value=[row]):
            c = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})["cache_tokens"]
        self.assertEqual((c["read"], c["write_5m"], c["write_1h"], c["input"]), (332_000, 400, 600, 1_100))

    def test_cache_savings_positive(self):
        self.assertGreater(self.out["summary"]["cache_savings"], 0)


if __name__ == "__main__":
    unittest.main()
