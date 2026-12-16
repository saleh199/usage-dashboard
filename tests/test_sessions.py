"""Prompt attribution, session drill-down, tool-failure categories, repeated calls and wasted
cache writes. Run: python3 -m unittest discover -s tests -v"""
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
from collectors._pricing import price, unit_rates  # noqa: E402
from collectors.cost_savings import cache_waste, idle_gaps  # noqa: E402
from collectors.tool_and_hooks import error_kind  # noqa: E402
from collectors.transcript_index import TranscriptIndex, parse_ts, prompt_text  # noqa: E402
from test_transcript_index import SID, assistant, ts, usage, write  # noqa: E402

HUMAN = {"kind": "human"}


def prompt(off, text, origin=HUMAN, **kw):
    d = {"type": "user", "timestamp": ts(off), "sessionId": SID, "cwd": "/tmp/proj",
         "message": {"role": "user", "content": text}, **kw}
    if origin is not None:
        d["origin"] = origin
    return d


def tool_use(tid, name, inp):
    return [{"type": "tool_use", "id": tid, "name": name, "input": inp}]


def result(off, tid, text="ok", error=False):
    return {"type": "user", "timestamp": ts(off), "sessionId": SID, "promptId": "p", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "is_error": error, "content": text}]}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name) / "-tmp-proj"
        self.main = self.proj / f"{SID}.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def index(self):
        ix = TranscriptIndex(Path(self.tmp.name), min_refresh_interval=0)
        ix.refresh(force=True)
        return ix


class PromptTests(Base):
    def setUp(self):
        super().setUp()
        write(self.main, [
            {"type": "ai-title", "aiTitle": "Fix the build", "sessionId": SID},
            assistant("m0", 0, "claude-opus-5-5", [], usage(10, 0, 0, 1)),        # before any prompt (resumed)
            prompt(1, "fix the build"),
            assistant("a1", 2, "claude-opus-5-5", tool_use("tu_bash", "Bash", {"command": "make"}), usage(100, 0, 0, 10)),
            result(3, "tu_bash", "Exit code 2\nmake: *** [all] Error 1", error=True),
            assistant("a2", 4, "claude-opus-5-5", tool_use("tu_ag", "Agent", {"subagent_type": "test-runner"}),
                      usage(100, 0, 0, 10)),
            result(5, "tu_ag", "done"),
            prompt(6, "<local-command-caveat>x</local-command-caveat>", origin=None, isMeta=True),
            {"type": "system", "subtype": "compact_boundary", "timestamp": ts(7), "sessionId": SID,
             "compactMetadata": {"trigger": "auto", "preTokens": 200000, "postTokens": 28000, "durationMs": 5000}},
            prompt(8, "<command-name>/review</command-name>\n<command-args>main</command-args>"),
            assistant("b1", 9, "claude-opus-5-5", [], usage(1000, 0, 0, 100)),
        ])
        sub = self.proj / SID / "subagents" / "agent-s1.jsonl"
        # The run's calls land after prompt 2 started, but it was spawned by prompt 1's Agent call.
        write(sub, [assistant("s1", 10, "claude-haiku-5-5", [], usage(5000, 0, 0, 50), agent=True)])
        (sub.parent / "agent-s1.meta.json").write_text(json.dumps(
            {"agentType": "test-runner", "toolUseId": "tu_ag", "description": "Run tests"}))
        self.ix = self.index()

    def test_prompts_detected_and_calls_tagged(self):
        fs = self.ix.files[str(self.main)]
        self.assertEqual([p["text"] for p in fs.prompts], ["fix the build", "/review main"])
        self.assertEqual(fs.title, "Fix the build")
        tags = {m["id"]: m["prompt"] for m in self.ix.view().messages()}
        self.assertEqual(tags, {"m0": -1, "a1": 0, "a2": 0, "b1": 1, "s1": 0})  # s1 via meta.toolUseId
        self.assertEqual({c["id"]: c["prompt"] for c in self.ix.view().tool_calls()}, {"tu_bash": 0, "tu_ag": 0})

    def test_cost_per_prompt_includes_spawned_subagents(self):
        out = REGISTRY["sessions"]["collect"](self.ix.view(), {})
        by = {r["index"]: r for r in out["top_prompts"]}
        cost = lambda mid: price(next(m for m in self.ix.view().messages() if m["id"] == mid))["total"]
        self.assertAlmostEqual(by[0]["cost"], round(cost("a1") + cost("a2") + cost("s1"), 4))
        self.assertEqual((by[0]["calls"], by[0]["subagent_calls"], by[0]["errors"], by[0]["agents"]),
                         (3, 1, 1, ["test-runner"]))
        self.assertEqual(by[-1]["text"], "(before first prompt)")
        self.assertEqual(out["summary"]["prompts"], 2)  # the pre-prompt bucket is not a prompt

    def test_session_detail(self):
        out = REGISTRY["sessions"]["collect"](self.ix.view(), {})
        self.assertEqual(out["selected"], SID)
        d = out["detail"]
        self.assertEqual((d["meta"]["prompts"], d["meta"]["compactions"], d["meta"]["subagent_runs"]), (2, 1, 1))
        self.assertEqual(d["subagents"][0]["prompt_n"], 1)
        self.assertEqual([e["kind"] for e in d["events"]],
                         ["prompt", "tool error", "compaction", "prompt", "subagent"])
        self.assertIn("non-zero exit", d["events"][1]["detail"])

    def test_old_transcripts_without_origin_fall_back_to_text(self):
        write(self.main, [prompt(20, "plain prompt", origin=None)])  # file already uses origin: ignored
        self.assertEqual(len(self.index().files[str(self.main)].prompts), 2)
        other = self.proj / "other.jsonl"
        write(other, [prompt(0, "old style", origin=None), prompt(1, "<command-name>/x</command-name>", origin=None),
                      result(2, "t", "ok")])
        self.assertEqual([p["text"] for p in self.index().files[str(other)].prompts], ["old style"])

    def test_prompt_text(self):
        self.assertEqual(prompt_text('<pasted_content id="a">\nhello\n  world</pasted_content> go'), "[pasted] hello world go")


class FailureTests(Base):
    def test_error_kinds(self):
        cases = {"Exit code 1\nboom": "non-zero exit",
                 "Permission for this action was denied by the Claude Code auto mode classifier": "permission denied",
                 "The user doesn't want to proceed with this tool use.": "permission denied",
                 "<tool_use_error>File has been modified since read</tool_use_error>": "tool input error",
                 "Command timed out after 2m": "timeout", "File does not exist.": "not found", "weird": "other"}
        for text, kind in cases.items():
            self.assertEqual(error_kind({"error": text}), kind, text)
        self.assertEqual(error_kind({"error": "Exit code 1", "hook_block": {"tool": "Bash"}}), "hook block")

    def test_odd_input_types_do_not_crash(self):
        write(self.main, [
            prompt(0, "go"),
            assistant("x1", 1, "claude-opus-5-5", tool_use("tx", "Agent", {"description": 5, "subagent_type": ["a"]}),
                      usage(1, 0, 0, 1)),
            result(2, "tx", "Exit code 1", error=True),
            {"type": "user", "timestamp": ts(3), "sessionId": SID, "origin": HUMAN,
             "message": {"role": "user", "content": [{"type": "text", "text": None}, {"type": "text", "text": "hi"}]}},
        ])
        ix = self.index()
        self.assertEqual(sum(f.bad_lines for f in ix.files.values()), 0)
        self.assertEqual([p["text"] for p in ix.files[str(self.main)].prompts], ["go", "hi"])
        out = REGISTRY["tool_and_hooks"]["collect"](ix.view(), {})
        self.assertEqual(out["failures"][0]["input"], "")

    def test_repeats_and_loops(self):
        rows = [prompt(0, "go")]
        for i in range(3):  # back-to-back identical Bash calls, the first one failing -> loop
            rows += [assistant(f"b{i}", 1 + i, "claude-opus-5-5", tool_use(f"tb{i}", "Bash", {"command": "make"}), usage(1, 0, 0, 1)),
                     result(1 + i, f"tb{i}", "Exit code 2" if i == 0 else "ok", error=i == 0)]
        for i in range(3):  # identical Reads with other calls in between -> repeated, not a loop
            rows += [assistant(f"r{i}", 10 + 2 * i, "claude-opus-5-5", tool_use(f"tr{i}", "Read", {"file_path": "/a"}), usage(1, 0, 0, 1)),
                     assistant(f"g{i}", 11 + 2 * i, "claude-opus-5-5", tool_use(f"tg{i}", "Grep", {"pattern": f"x{i}"}), usage(1, 0, 0, 1))]
        rows += [assistant("e0", 30, "claude-opus-5-5", tool_use("te0", "Edit", {"file_path": "/a", "old_string": "1"}), usage(1, 0, 0, 1)),
                 assistant("e1", 31, "claude-opus-5-5", tool_use("te1", "Edit", {"file_path": "/a", "old_string": "2"}), usage(1, 0, 0, 1)),
                 assistant("e2", 32, "claude-opus-5-5", tool_use("te2", "Edit", {"file_path": "/a", "old_string": "3"}), usage(1, 0, 0, 1))]
        write(self.main, rows)
        out = REGISTRY["tool_and_hooks"]["collect"](self.index().view(), {})
        rep = {r["tool"]: r for r in out["repeats"]}
        self.assertEqual(set(rep), {"Bash", "Read"})  # different Edit inputs are not repeats
        self.assertEqual((rep["Bash"]["count"], rep["Bash"]["streak"], rep["Bash"]["loop"], rep["Bash"]["errors"]), (3, 3, True, 1))
        self.assertEqual((rep["Read"]["streak"], rep["Read"]["loop"]), (1, False))
        self.assertEqual((out["summary"]["loops"], out["summary"]["repeat_waste"]), (1, 4))
        self.assertEqual(out["error_kinds"], [{"kind": "non-zero exit", "errors": 1, "tools": "Bash 1"}])
        self.assertEqual(out["failures"][0]["error"], "Exit code 2")


class CacheWasteTests(Base):
    def _usage(self, i, cw, cr, o):
        u = usage(i, cw, cr, o)
        u["cache_creation"] = {"ephemeral_5m_input_tokens": cw, "ephemeral_1h_input_tokens": 0}
        return u

    def setUp(self):
        super().setUp()
        write(self.main, [
            assistant("c1", 0, "claude-opus-5-5", [], self._usage(1, 1000, 0, 1)),      # read by c2
            assistant("c2", 60, "claude-opus-5-5", [], self._usage(1, 500, 1000, 1)),   # read by c3
            assistant("c3", 120, "claude-opus-5-5", [], self._usage(1, 200, 1500, 1)),  # last call: never read
            assistant("c4", 1000, "claude-opus-5-5", [], self._usage(1, 300, 0, 1)),    # >5 min later: c3 expired
        ])
        self.ix = self.index()
        self.t3 = parse_ts(ts(120))

    def test_unread_writes_after_ttl(self):
        threads = list(self.ix.view().thread_list())
        tot, rows = cache_waste(threads, 0, now=self.t3 + 10_000)
        self.assertEqual(tot["tokens"], 200 + 300)   # c3 (expired before c4) + c4 (last call)
        self.assertEqual(tot["written"], 2000)
        unit = price({"model": "claude-opus-5-5", "input_tokens": 0, "cache_creation_input_tokens": 1,
                      "cache_read_input_tokens": 0, "output_tokens": 0, "cache_write_5m": 1})["total"]
        self.assertAlmostEqual(tot["cost"], 500 * unit)
        self.assertAlmostEqual(tot["premium"], 500 * unit * (1 - 4 / 5))  # 5m write $5 vs input $4 per MTok
        self.assertEqual(rows[0]["last_call_tokens"], 300)

    def test_writes_still_inside_ttl_are_pending(self):
        threads = list(self.ix.view().thread_list())
        tot, _ = cache_waste(threads, 0, now=parse_ts(ts(1000)) + 10)
        self.assertEqual((tot["tokens"], tot["pending_tokens"]), (200, 300))

    def test_partly_read_write_inside_ttl_is_pending(self):
        write(self.main, [assistant("c5", 1010, "claude-opus-5-5", [], self._usage(1, 0, 100, 1))])
        tot, _ = cache_waste(list(self.index().view().thread_list()), 0, now=parse_ts(ts(1010)) + 10)
        self.assertEqual((tot["tokens"], tot["pending_tokens"]), (200, 200))

    def test_model_filter_applies_to_writes(self):
        write(self.main, [assistant("h1", 2000, "claude-haiku-5-5", [], self._usage(1, 700, 0, 1))])
        ix = self.index()
        threads = list(ix.view().thread_list())
        haiku = ix.view(model="haiku")
        tot, _ = cache_waste(threads, 0, now=self.t3 + 10_000, ok=haiku._ok_model)
        self.assertEqual((tot["tokens"], tot["written"]), (700, 700))

    def test_partial_read_counts_the_unread_part(self):
        write(self.main, [assistant("c5", 1010, "claude-opus-5-5", [], self._usage(1, 0, 100, 1))])  # reads 100 of c4's 300
        tot, _ = cache_waste(list(self.index().view().thread_list()), 0, now=self.t3 + 10_000)
        self.assertEqual(tot["tokens"], 200 + 200)


def ttl_usage(cw, cr, ttl):
    u = usage(1, cw, cr, 1)
    u["cache_creation"] = {"ephemeral_5m_input_tokens": cw if ttl == "5m" else 0,
                           "ephemeral_1h_input_tokens": cw if ttl == "1h" else 0}
    return u


class IdleGapTests(Base):
    # Opus 5.5 per M: cache write 5m 5, 1h 8, read 0.20.
    W5, W1, R = 5e-6, 8e-6, 0.2e-6

    def gaps(self, rows, **kw):
        write(self.main, rows)
        return idle_gaps(list(self.index().view().thread_list()), 0, **kw)

    def test_rebuild_after_break_longer_than_ttl(self):
        g = self.gaps([
            assistant("c1", 0, "claude-opus-5-5", [], ttl_usage(1000, 0, "1h")),
            assistant("c2", 60, "claude-opus-5-5", [], ttl_usage(100, 1000, "1h")),     # 1 min: read
            assistant("c3", 660, "claude-opus-5-5", [], ttl_usage(50, 1100, "1h")),     # 10 min: still read (1h TTL)
            assistant("c4", 7960, "claude-opus-5-5", [], ttl_usage(1200, 0, "1h")),     # 2 h: 1150 rewritten
        ])
        self.assertEqual((g["rebuilds"], g["gaps_over_ttl"], g["rebuilt_tokens"]), (1, 1, 1150))
        self.assertAlmostEqual(g["rebuild_cost_est"], round(1150 * (self.W1 - self.R), 4))
        self.assertEqual([b["gaps"] for b in g["buckets"]], [1, 1, 0, 0, 0, 1])
        self.assertEqual(g["events"][0]["gap_s"], 7300)
        self.assertEqual(g["share_1h_pct"], 100.0)
        # 1h premium on every write, except the 10-min break where only the 50 new tokens are written;
        # a 5m cache would have rewritten the 1100 carried tokens there instead of reading them.
        premium = (1000 + 100 + 50 + 1200) * (self.W1 - self.W5)
        avoided = 1100 * (self.W5 - self.R)
        self.assertAlmostEqual(g["premium_1h_est"], round(premium, 4))
        self.assertAlmostEqual(g["avoided_by_1h_est"], round(avoided, 4))
        self.assertAlmostEqual(g["net_1h_saves_est"], round(avoided - premium, 4), places=4)
        self.assertAlmostEqual(g["cache_cost_5m_est"] - g["cache_cost_1h_est"], g["net_1h_saves_est"], places=3)

    def test_five_minute_ttl_break(self):
        g = self.gaps([
            assistant("c1", 0, "claude-opus-5-5", [], ttl_usage(1000, 0, "5m")),
            assistant("c2", 600, "claude-opus-5-5", [], ttl_usage(1100, 0, "5m")),      # 10 min: 1000 rewritten
        ])
        self.assertEqual((g["rebuilds"], g["rebuilt_tokens"], g["events"][0]["ttl"]), (1, 1000, "5m"))
        self.assertAlmostEqual(g["rebuild_cost_est"], round(1000 * (self.W5 - self.R), 4))

    def test_short_gap_rebuild_is_not_an_idle_cost(self):
        g = self.gaps([  # rewritten within the TTL (e.g. compaction): not the break's fault
            assistant("c1", 0, "claude-opus-5-5", [], ttl_usage(1000, 0, "5m")),
            assistant("c2", 30, "claude-opus-5-5", [], ttl_usage(1000, 0, "5m")),
        ])
        self.assertEqual((g["rebuilds"], g["gaps_over_ttl"], g["rebuild_cost_est"]), (0, 0, 0))

    def test_model_switch_is_not_a_break(self):
        g = self.gaps([  # Opus, then Haiku two hours later: Haiku's cold cache is not a rebuild of Opus context
            assistant("c1", 0, "claude-opus-5-5", [], ttl_usage(150_000, 0, "1h")),
            assistant("c2", 7200, "claude-haiku-5-5", [], ttl_usage(20_000, 0, "1h")),
            assistant("c3", 7260, "claude-opus-5-5", [], ttl_usage(1000, 0, "1h")),   # Opus again: 7260 s after c1
        ])
        self.assertEqual((g["rebuilds"], g["rebuilt_tokens"]), (1, 1000))
        self.assertEqual(g["events"][0]["model"], "claude-opus-5-5")
        self.assertEqual(sum(b["gaps"] for b in g["buckets"]), 1)

    def test_partial_ttl_split_goes_to_default(self):
        u = ttl_usage(1000, 0, "1h")
        u["cache_creation"]["ephemeral_1h_input_tokens"] = 400  # 600 unsplit -> default TTL (5m)
        g = self.gaps([assistant("c1", 0, "claude-opus-5-5", [], u)])
        self.assertEqual(g["share_1h_pct"], 40.0)

    def test_model_filter_and_unit_rates(self):
        g = self.gaps([
            assistant("c1", 0, "claude-opus-5-5", [], ttl_usage(1000, 0, "5m")),
            assistant("c2", 600, "claude-opus-5-5", [], ttl_usage(1000, 0, "5m")),
        ], ok=lambda m: "haiku" in m["model"])
        self.assertEqual((g["rebuilds"], g["buckets"][1]["gaps"]), (0, 0))
        m = {"model": "claude-haiku-5-5", "input_tokens": 0, "cache_creation_input_tokens": 200_000,
             "cache_read_input_tokens": 0, "output_tokens": 0, "cache_write_5m": 200_000}
        self.assertAlmostEqual(unit_rates(m)["cache_write_5m"] * 200_000, price(m)["total"])  # long-context tier


if __name__ == "__main__":
    unittest.main()
