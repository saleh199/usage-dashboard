"""Advisor tool: server_tool_use + usage.iterations advisor_message, priced on the advisor's model.

Shapes copied from a real Claude Code 2.1.34x transcript (advice content redacted there too).
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin" / "dashboard"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from collectors import REGISTRY  # noqa: E402
from collectors._pricing import price  # noqa: E402
from collectors.cost_savings import cache_waste  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402
from test_transcript_index import SID, assistant, ts, usage, write  # noqa: E402

ADV = {"input_tokens": 61840, "output_tokens": 2534, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
       "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0},
       "type": "advisor_message", "model": "claude-opus-5-5"}


def advisor_usage():
    """Top-level usage sums only the `message` iterations; the advisor's tokens are only in iterations."""
    u = usage(4, 4553, 117307, 926)
    u["cache_creation"] = {"ephemeral_1h_input_tokens": 3427, "ephemeral_5m_input_tokens": 1126}
    u["inference_geo"] = "global"
    u["iterations"] = [
        {"input_tokens": 2, "output_tokens": 249, "cache_read_input_tokens": 56940, "cache_creation_input_tokens": 3427,
         "type": "message"},
        ADV,
        {"input_tokens": 2, "output_tokens": 677, "cache_read_input_tokens": 60367, "cache_creation_input_tokens": 1126,
         "type": "message"},
    ]
    return u


class AdvisorAgentTests(unittest.TestCase):
    """usage-saver:advisor is a consultation, not work moved off the main thread."""

    def test_it_costs_money_but_claims_no_savings(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / "-tmp-proj" / SID
            write(session.with_suffix(".jsonl"), [
                assistant("msg_m", 10, "claude-sonnet-5-5", [{"type": "text", "text": "a"}], usage(2, 0, 100, 10))])
            run = session / "subagents" / "agent-adv.jsonl"
            write(run, [assistant("msg_s", 20, "claude-opus-5-5", [{"type": "text", "text": "b"}],
                                  usage(2, 9000, 0, 500))])
            run.with_suffix(".meta.json").write_text(json.dumps({"agentType": "usage-saver:advisor"}))
            ix = TranscriptIndex(Path(tmp), min_refresh_interval=0)
            ix.refresh(force=True)
            out = REGISTRY["cost_savings"]["collect"](ix.view(), {})
        row = next(a for a in out["by_agent"] if a["agent_type"] == "usage-saver:advisor")
        self.assertGreater(row["cost"], 0)
        self.assertEqual((row["routing_savings"], row["isolation_savings_est"]), (0, 0))
        self.assertEqual(out["isolation_runs"], [])


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.main = self.root / "-tmp-proj" / f"{SID}.jsonl"
        call = {"type": "server_tool_use", "id": "srvtoolu_1", "name": "advisor", "input": {}, "caller": {"type": "direct"}}
        result = {"type": "advisor_tool_result", "tool_use_id": "srvtoolu_1",
                  "content": {"type": "advisor_redacted_result", "encrypted_content": "xx"}}
        write(self.main, [
            {"type": "user", "timestamp": ts(0), "sessionId": SID, "cwd": "/tmp/proj",
             "message": {"role": "user", "content": "hi"}},
            {"type": "attachment", "timestamp": ts(0), "sessionId": SID, "attachment": {
                "type": "advisor_tool", "available": True, "model": "claude-opus-5-5", "toolChange": "add"}},
            assistant("msg_a", 10, "claude-opus-5-5", [call], advisor_usage()),
            assistant("msg_a", 35, "claude-opus-5-5", [result], advisor_usage()),  # same response, 25 s later
            assistant("msg_a", 36, "claude-opus-5-5", [{"type": "text", "text": "done"}], advisor_usage()),
        ])
        self.ix = TranscriptIndex(self.root, min_refresh_interval=0)
        self.ix.refresh(force=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_advisor_tokens_are_a_separate_priced_call(self):
        msgs = list(self.ix.view().messages())
        adv = [m for m in msgs if m.get("advisor")]
        self.assertEqual(len(msgs), 2)  # the caller's call + one advisor run, deduped over 3 lines
        self.assertEqual((adv[0]["input_tokens"], adv[0]["output_tokens"]), (61840, 2534))
        # 61,840 x $4/M + 2,534 x $20/M on Opus 5.5
        self.assertAlmostEqual(adv[0]["cost"]["total"], 61840 * 4e-6 + 2534 * 20e-6, places=6)
        caller = [m for m in msgs if not m.get("advisor")][0]
        self.assertEqual(caller["output_tokens"], 926)  # top-level usage unchanged, no double count
        self.assertAlmostEqual(price(caller)["total"], caller["cost"]["total"])

    def test_prompt_size_uses_one_leg_not_the_sum(self):
        with self.main.open("a") as f:
            f.write(json.dumps(assistant("msg_b", 40, "claude-opus-5-5", [{"type": "text", "text": "ok"}],
                                         usage(2, 4544, 61493, 10))) + "\n")
        self.ix.refresh(force=True)
        out = REGISTRY["context_health"]["collect"](self.ix.view(), {})
        self.assertEqual(out["totals"]["busts"], 0)
        self.assertEqual(out["curve"][0]["context"], 2 + 1126 + 60367)
        self.assertEqual(out["curve"][0]["cache_read"], 60367)
        fs = next(fs for fs, _ in self.ix.view().thread_list())
        self.assertEqual(fs.later_calls(0), 2)
        _, rows = cache_waste(list(self.ix.view().thread_list()), 0, now=2e10)
        # msg_a's last-leg write (1,126) was read by msg_b; only msg_b's own write is unread
        self.assertEqual(rows[0]["wasted_tokens"], 4544)

    def test_real_prefix_loss_is_still_a_bust(self):
        with self.main.open("a") as f:
            f.write(json.dumps(assistant("msg_b", 40, "claude-opus-5-5", [{"type": "text", "text": "ok"}],
                                         usage(2, 60000, 1000, 10))) + "\n")
        self.ix.refresh(force=True)
        self.assertEqual(REGISTRY["context_health"]["collect"](self.ix.view(), {})["totals"]["busts"], 1)

    def test_cost_totals_include_advisor(self):
        msgs = list(self.ix.view().messages())
        out = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})
        self.assertAlmostEqual(out["summary"]["claude_code_cost"], round(sum(m["cost"]["total"] for m in msgs), 4), places=4)

    def test_collector_counts_latency_and_share(self):
        out = REGISTRY["advisor"]["collect"](self.ix.view(), {})
        s = out["summary"]
        self.assertEqual((s["calls"], s["sessions"], s["errors"], s["unanswered"]), (1, 1, 0, 0))
        self.assertEqual(s["median_latency_s"], 25.0)
        self.assertEqual(s["enabled_sessions"], 1)
        self.assertGreater(s["share_pct"], 50)  # the advisor run costs more than the call around it
        self.assertEqual(out["recent"][0]["status"], "ok")

    def toggle(self, second, available):
        return {"type": "attachment", "timestamp": ts(second), "sessionId": SID, "attachment": {
            "type": "advisor_tool", "available": available, "model": "claude-opus-5-5",
            "toolChange": "add" if available else "remove"}}

    def builtin(self, **filters):
        self.ix.refresh(force=True)
        return REGISTRY["advisor"]["collect"](self.ix.view(**filters), {})["builtin"]

    def test_builtin_state_is_the_newest_record_whatever_the_filters(self):
        self.assertTrue(self.builtin()["available"])
        with self.main.open("a") as f:
            f.write(json.dumps(self.toggle(90, False)) + "\n")
        for filters in ({}, {"since": 2e10}, {"project": "nope"}, {"model": "haiku"}, {"session": "nope"}):
            got = self.builtin(**filters)
            self.assertEqual((got["available"], got["session_id"]), (False, SID), filters)

    def test_builtin_state_is_on_after_a_later_call_from_any_thread(self):
        with self.main.open("a") as f:
            f.write(json.dumps(self.toggle(1, False)) + "\n")  # before the fixture's calls
        self.assertTrue(self.builtin()["available"])
        self.assertTrue(self.builtin(since=2e10)["available"])

    def test_builtin_state_ignores_subagents_and_is_none_without_a_record(self):
        sub = self.main.parent / SID / "subagents" / "agent-adv1.jsonl"
        write(sub, [self.toggle(90, False)])
        self.assertTrue(self.builtin()["available"])
        self.main.unlink()  # write() appends, so start the main thread over
        write(self.main, [assistant("msg_z", 10, "claude-opus-5-5", [], usage(1, 0, 0, 1))])
        self.assertIsNone(self.builtin())

    def test_server_tool_listed_but_not_a_repeat_or_context_bust(self):
        tools = REGISTRY["tool_and_hooks"]["collect"](self.ix.view(), {})
        self.assertIn("advisor", [t["tool"] for t in tools["tools"]])
        ctx = REGISTRY["context_health"]["collect"](self.ix.view(), {})
        self.assertEqual(ctx["totals"]["busts"], 0)
        self.assertEqual(len(ctx["curve"]), 1)  # only the caller's call is on the context curve

    def test_model_filter_applies_to_advisor_model(self):
        self.assertEqual(sum(1 for m in self.ix.view(model="sonnet").messages() if m.get("advisor")), 0)
        self.assertEqual(sum(1 for m in self.ix.view(model="opus").messages() if m.get("advisor")), 1)

    def test_two_calls_in_one_response_pair_in_order(self):
        calls = [{"type": "server_tool_use", "id": f"srv_{i}", "name": "advisor", "input": {}} for i in (1, 2)]
        res = [{"type": "advisor_tool_result", "tool_use_id": "srv_1", "content": {"type": "advisor_redacted_result"}}]
        u = advisor_usage()
        u["iterations"].insert(2, {**ADV, "input_tokens": 70000, "output_tokens": 100})
        write(self.main, [assistant("msg_b", 50, "claude-opus-5-5", calls, u),
                          assistant("msg_b", 60, "claude-opus-5-5", res, u)])
        self.ix.refresh(force=True)
        got = {c["tool_use_id"]: c for c in self.ix.view().advisor_calls() if c["msg_id"] == "msg_b"}
        self.assertEqual(got["srv_1"]["input_tokens"], 61840)
        self.assertEqual(got["srv_2"]["input_tokens"], 70000)
        self.assertEqual((got["srv_1"]["latency_s"], got["srv_2"]["answered"]), (10.0, False))
        out = REGISTRY["advisor"]["collect"](self.ix.view(), {})
        self.assertEqual((out["summary"]["calls"], out["summary"]["unanswered"]), (3, 1))

    def test_subagent_advisor_is_not_a_routing_choice(self):
        sub = self.main.parent / SID / "subagents" / "agent-adv1.jsonl"
        u = advisor_usage()
        write(sub, [assistant("msg_s", 70, "claude-haiku-5-5", [], u, agent=True)])
        sub.with_name("agent-adv1.meta.json").write_text('{"agentType": "code-explorer"}')
        self.ix.refresh(force=True)
        mr = REGISTRY["model_routing"]["collect"](self.ix.view(), {})
        agent = next(a for a in mr["agents"] if a["agent_type"] == "code-explorer")
        self.assertEqual((agent["observed_models"], agent["status"] != "mismatch"), (["haiku"], True))
        cs = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})
        row = next(a for a in cs["by_agent"] if a["agent_type"] == "code-explorer")
        self.assertEqual(row["calls"], 1)  # the haiku call only
        advisor = sum(m["cost"]["total"] for m in self.ix.view().messages() if m.get("advisor") and m["is_subagent"])
        self.assertGreater(advisor, 0)
        self.assertAlmostEqual(row["advisor_cost"], advisor, places=4)  # shown beside the run cost, not inside it
        self.assertAlmostEqual(agent["advisor_cost"], advisor, places=4)
        opus = REGISTRY["model_routing"]["collect"](self.ix.view(model="opus"), {})  # only the advisor run is left
        row = next(a for a in opus["agents"] if a["agent_type"] == "code-explorer")
        self.assertEqual((row["calls"], row["status"] != "unused"), (0, True))

    def test_reconciliation_counts_advisor_cost(self):
        write(self.main, [{"type": "cost-state", "startTime": 1, "totalCostUSD": 1.0, "modelUsage": {}}])
        self.ix.refresh(force=True)
        cs = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})
        want = sum(m["cost"]["total"] for m in self.ix.view().messages())
        self.assertAlmostEqual(cs["reconciliation"][0]["computed_usd"], round(want, 4), places=4)


if __name__ == "__main__":
    unittest.main()
