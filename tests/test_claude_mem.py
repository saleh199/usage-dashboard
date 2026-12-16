"""claude-mem collector tests (synthetic DB, plugin hooks.json and transcripts).
Run: python3 -m unittest discover -s tests -v"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin" / "dashboard"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from collectors import REGISTRY, claude_mem  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402
from test_transcript_index import SID, assistant, ts, usage, write  # noqa: E402

NOW_MS = int(time.time() * 1000)


def make_db(path):
    c = sqlite3.connect(path)
    c.executescript("""
      create table sdk_sessions (id integer primary key, content_session_id text, memory_session_id text,
        project text, platform_source text, started_at_epoch integer);
      create table observer_model_calls (call_id text, session_db_id integer, ended_at_epoch integer, provider text,
        model text, billing text, input_tokens integer, cache_creation_tokens integer, cache_read_tokens integer,
        output_tokens integer, has_reported_usage integer, call_count integer, cache_creation_1h_tokens integer);
      create table observations (id integer primary key, memory_session_id text, project text, type text,
        created_at_epoch integer, discovery_tokens integer);
      create table session_summaries (id integer primary key, memory_session_id text, project text,
        created_at_epoch integer, discovery_tokens integer);
    """)
    c.execute("insert into sdk_sessions values (1, ?, 'mem-1', 'proj', 'claude', ?)", (SID, NOW_MS))
    c.execute("insert into sdk_sessions values (2, 'other', 'mem-2', 'elsewhere', 'opencode', ?)", (NOW_MS,))
    # 1M input + 1M output on Haiku 5.5 (prompt > 100K -> long-context rates $0.50 / $2.50)
    c.execute("insert into observer_model_calls values ('a', 1, ?, 'claude', 'claude-haiku-5-5', 'subscription', "
              "1000000, 0, 0, 1000000, 1, 1, 0)", (NOW_MS,))
    # small call: 1000 in / 1000 out at short-context rates
    c.execute("insert into observer_model_calls values ('b', 2, ?, 'claude', 'claude-haiku-5-5', 'subscription', "
              "1000, 0, 0, 1000, 1, 2, 0)", (NOW_MS,))
    c.executemany("insert into observations (memory_session_id, project, type, created_at_epoch, discovery_tokens) "
                  "values (?, ?, ?, ?, ?)", [("mem-1", "proj", "discovery", NOW_MS, 500),
                                             ("mem-1", "proj", "bugfix", NOW_MS, 300),
                                             ("mem-2", "elsewhere", "discovery", NOW_MS, 100)])
    c.execute("insert into session_summaries (memory_session_id, project, created_at_epoch, discovery_tokens) "
              "values ('mem-1', 'proj', ?, 50)", (NOW_MS,))
    c.commit()
    c.close()


class ClaudeMemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        db = root / "claude-mem.db"
        make_db(db)
        hooks = root / "plugins" / "cache" / "thedotmack" / "claude-mem" / "1.0.0" / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "hooks.json").write_text(json.dumps({"hooks": {
            "SessionStart": [{"hooks": [{"type": "command", "command": "node",
                                         "args": ["${CLAUDE_PLUGIN_ROOT}/scripts/launcher.cjs"]}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "claude-mem", "args": ["summarize"], "async": True}]}]}}))
        self.env = {k: os.environ.get(k) for k in ("CLAUDE_MEM_DB", "CLAUDE_PLUGINS_DIR")}
        os.environ["CLAUDE_MEM_DB"] = str(db)
        os.environ["CLAUDE_PLUGINS_DIR"] = str(root / "plugins")
        proj = root / "projects" / "-tmp-proj"
        write(proj / f"{SID}.jsonl", [
            {"type": "attachment", "timestamp": ts(0), "sessionId": SID, "cwd": "/tmp/proj", "attachment": {
                "type": "hook_additional_context", "hookEvent": "SessionStart", "hookName": "SessionStart",
                "content": ["Access Claude-Mem Rules + Tools\n" + "x" * 3968, "<EXTREMELY_IMPORTANT>superpowers" + "y" * 400]}},
            {"type": "attachment", "timestamp": ts(0), "sessionId": SID, "attachment": {
                "type": "hook_success", "hookEvent": "SessionStart", "hookName": "SessionStart:startup",
                "command": "node ${CLAUDE_PLUGIN_ROOT}/scripts/launcher.cjs", "durationMs": 4000, "exitCode": 0}},
            {"type": "attachment", "timestamp": ts(0), "sessionId": SID, "attachment": {
                "type": "hook_success", "hookEvent": "Stop", "hookName": "Stop",
                "command": "claude-mem summarize", "durationMs": 9000, "exitCode": 0}},
            {"type": "attachment", "timestamp": ts(0), "sessionId": SID, "attachment": {
                "type": "hook_success", "hookEvent": "SessionStart", "hookName": "SessionStart:startup",
                "command": "\"${CLAUDE_PLUGIN_ROOT}/hooks/run-hook.cmd\" session-start", "durationMs": 100, "exitCode": 0}},
            assistant("m1", 10, "claude-opus-5-5", [], usage(0, 0, 50_000, 100)),
            assistant("m2", 20, "claude-opus-5-5", [], usage(0, 0, 51_000, 100)),
        ])
        # An observer session as Claude Code records it: a subset of the DB's observer calls.
        obs = assistant("o1", 5, "claude-haiku-5-5", [], usage(1000, 0, 0, 1000))
        obs.update(sessionId="obs-session", cwd=str(Path.home() / ".claude-mem/observer-sessions/proj"))
        write(root / "projects" / "-obs" / "obs-session.jsonl", [obs])
        self.ix = TranscriptIndex(root / "projects", min_refresh_interval=0)
        self.ix.refresh(force=True)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def collect(self, **kw):
        return REGISTRY["claude_mem"]["collect"](self.ix.view(**kw), {})

    def test_observer_calls_priced_with_long_context_tier(self):
        ob = self.collect()["db"]["observer"]
        expected = (1_000_000 * 0.50 + 1_000_000 * 2.50 + 1000 * 0.10 + 1000 * 0.50) / 1e6
        self.assertAlmostEqual(ob["cost"], expected, places=6)
        self.assertEqual(ob["calls"], 3)  # call_count summed
        self.assertEqual(ob["billing"], {"subscription": 3})

    def test_project_and_session_scoping(self):
        ob = self.collect(session=SID)["db"]
        self.assertEqual(ob["observer"]["calls"], 1)
        self.assertEqual(ob["produced"]["observations"], 2)
        self.assertEqual(ob["produced"]["discovery_tokens"], 850)
        self.assertEqual(self.collect(project="~/x/elsewhere")["db"]["observer"]["calls"], 2)
        self.assertEqual(ob["sessions_by_platform"], {"claude": 1})  # session filter applies here too

    def test_injection_attribution_and_estimate(self):
        out = self.collect()
        self.assertEqual(out["summary"]["injections"], 1)  # superpowers block not counted
        self.assertEqual(out["summary"]["injected_tokens"], 1000)
        # 1000 tokens x (5m write $5 + 2 later reads x $0.20) on Opus 5.5
        self.assertAlmostEqual(out["summary"]["injected_cost_est"], 1000 * (5 + 2 * 0.2) / 1e6, places=6)

    def test_hook_attribution_via_hooks_json_and_async(self):
        out = self.collect()
        rows = {r["command"]: r for r in out["hooks"]}
        self.assertIn("node ${CLAUDE_PLUGIN_ROOT}/scripts/launcher.cjs", rows)
        self.assertNotIn("\"${CLAUDE_PLUGIN_ROOT}/hooks/run-hook.cmd\" session-start", rows)  # other plugin
        self.assertFalse(rows["claude-mem summarize"]["blocking"])
        self.assertEqual(out["summary"]["hook_time_s"], 4.0)  # async Stop hook excluded

    def test_cost_savings_counts_observer_from_db_not_transcripts(self):
        cs = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})
        observer = (1_000_000 * 0.50 + 1_000_000 * 2.50 + 1000 * 0.10 + 1000 * 0.50) / 1e6
        injected = 1000 * (5 + 2 * 0.2) / 1e6
        cm = cs["claude_mem"]
        self.assertEqual(cm["source"], "claude-mem.db")
        self.assertAlmostEqual(cm["observer_cost"], observer, places=6)  # observer transcript not added on top
        self.assertEqual(cm["observer_calls"], 3)
        self.assertAlmostEqual(cm["injected_cost_est"], injected, places=6)
        self.assertAlmostEqual(cs["summary"]["cost"], cs["summary"]["claude_code_cost"] + observer, places=4)
        self.assertNotIn("obs-session", {r["session_id"] for r in cs["sessions"]})
        row = next(r for r in cs["sessions"] if r["session_id"] == SID)
        self.assertAlmostEqual(row["claude_mem"], 3.0 + injected, places=4)  # call 'a' belongs to SID
        self.assertAlmostEqual(cs["scenarios"][-1]["cost"], cs["summary"]["cost"] - observer - injected, places=3)

    def test_cost_savings_falls_back_to_observer_transcripts(self):
        os.environ["CLAUDE_MEM_DB"] = "/nonexistent/claude-mem.db"
        cm = REGISTRY["cost_savings"]["collect"](self.ix.view(), {})["claude_mem"]
        self.assertEqual(cm["source"], "transcripts")
        self.assertAlmostEqual(cm["observer_cost"], (1000 * 0.10 + 1000 * 0.50) / 1e6, places=6)

    def test_missing_db(self):
        os.environ["CLAUDE_MEM_DB"] = "/nonexistent/claude-mem.db"
        out = self.collect()
        self.assertFalse(out["db"]["available"])
        self.assertTrue(out["installed"])  # still detected from hooks/injections


if __name__ == "__main__":
    unittest.main()
