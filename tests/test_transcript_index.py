"""Unit tests for the transcript indexer and collectors, on synthetic fixtures.

Run: python3 -m unittest discover -s tests -v      (from ./usage-dashboard)
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin" / "dashboard"))

from collectors import REGISTRY  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
AID = "abc123"
NOW = time.time()


def ts(offset):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - 600 + offset))


def assistant(mid, off, model, content, usage, agent=False):
    d = {"type": "assistant", "timestamp": ts(off), "sessionId": SID, "cwd": "/tmp/proj", "isSidechain": agent,
         "message": {"id": mid, "model": model, "role": "assistant", "content": content, "usage": usage}}
    if agent:
        d["agentId"] = AID
    return d


def usage(i, cw, cr, o):
    return {"input_tokens": i, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr, "output_tokens": o}


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.proj = self.root / "-tmp-proj"
        self.main = self.proj / f"{SID}.jsonl"
        # One API response streamed as 3 lines sharing message.id (thinking, text, tool_use);
        # usage is repeated and the output count grows -> must count once, with the max.
        write(self.main, [
            {"type": "user", "timestamp": ts(0), "sessionId": SID, "cwd": "/tmp/proj",
             "message": {"role": "user", "content": "hi"}},
            assistant("msg_1", 1, "claude-opus-5-5", [{"type": "thinking", "thinking": ""}], usage(3, 1000, 20000, 5)),
            assistant("msg_1", 1, "claude-opus-5-5", [{"type": "text", "text": "ok"}], usage(3, 1000, 20000, 40)),
            assistant("msg_1", 1, "claude-opus-5-5",
                      [{"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"command": "pytest -x"}}],
                      usage(3, 1000, 20000, 120)),
            {"type": "user", "timestamp": ts(2), "sessionId": SID, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "tu_1", "is_error": True,
                 "content": 'PreToolUse:Bash hook error: ["/h/route-noisy-bash.py"]: Blocked direct test execution. '
                            'Delegate test execution to the `test-runner` subagent instead.'}]}},
            assistant("msg_2", 3, "claude-opus-5-5",
                      [{"type": "tool_use", "id": "tu_2", "name": "Agent",
                        "input": {"subagent_type": "test-runner", "description": "run tests"}}],
                      usage(2, 500, 21000, 60)),
            {"type": "attachment", "timestamp": ts(3), "sessionId": SID, "attachment": {
                "type": "hook_success", "hookEvent": "PreToolUse", "hookName": "PreToolUse:Agent",
                "command": "it2 handle-agent-hook", "durationMs": 230, "exitCode": 0}},
        ])
        sub = self.proj / SID / "subagents" / f"agent-{AID}.jsonl"
        write(sub, [
            assistant("msg_s1", 10, "claude-haiku-5-5", [{"type": "text", "text": "a"}], usage(4, 8000, 0, 10), agent=True),
            assistant("msg_s1", 10, "claude-haiku-5-5", [{"type": "text", "text": "b"}], usage(4, 8000, 0, 90), agent=True),
        ])
        (sub.parent / f"agent-{AID}.meta.json").write_text(json.dumps({"agentType": "test-runner", "model": "claude-haiku-5-5"}))
        # internal record files must be ignored
        write(self.proj / SID / "subagents" / "model-calls" / "calls.jsonl.record", [{"type": "attachment"}])
        self.ix = TranscriptIndex(self.root, min_refresh_interval=0)
        self.ix.refresh(force=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_streaming_dedup_keeps_max_per_message(self):
        msgs = {m["id"]: m for m in self.ix.view().messages()}
        self.assertEqual(set(msgs), {"msg_1", "msg_2", "msg_s1"})
        self.assertEqual(msgs["msg_1"]["output_tokens"], 120)
        self.assertEqual(msgs["msg_1"]["cache_read_input_tokens"], 20000)
        self.assertEqual(msgs["msg_s1"]["output_tokens"], 90)
        st = self.ix.view().stats()
        self.assertEqual((st["raw_assistant_lines"], st["dedup_messages"]), (6, 3))

    def test_subagent_linked_to_parent_and_named(self):
        sub = [m for m in self.ix.view().messages() if m["is_subagent"]]
        self.assertEqual(len(sub), 1)
        self.assertEqual(sub[0]["agent_type"], "test-runner")
        self.assertEqual(sub[0]["session_id"], SID)
        self.assertEqual(sub[0]["family"], "haiku")
        self.assertEqual(len(self.ix.files), 2)  # calls.jsonl.record skipped

    def test_hook_block_parsed_and_followed_through(self):
        out = REGISTRY["tool_and_hooks"]["collect"](self.ix.view(), {})
        self.assertEqual(out["summary"]["hook_blocks"], 1)
        b = out["interceptions"][0]
        self.assertEqual(b["routed_to"], "test-runner")
        self.assertEqual(b["command"], "pytest -x")
        self.assertTrue(b["delegated"])
        self.assertEqual(out["hooks"][0]["runs"], 1)

    def test_model_routing_totals(self):
        out = REGISTRY["model_routing"]["collect"](self.ix.view(), {})
        self.assertEqual(out["families"]["opus"]["output"], 180)
        self.assertEqual(out["families"]["haiku"]["cache_write"], 8000)
        self.assertEqual(out["split"]["subagent"]["calls"], 1)

    def test_filters(self):
        self.assertEqual(len(list(self.ix.view(model="haiku").messages())), 1)
        self.assertEqual(len(list(self.ix.view(project="/nope").messages())), 0)
        self.assertEqual(len(list(self.ix.view(since=NOW + 10).messages())), 0)

    def test_incremental_append_and_partial_line(self):
        gen = self.ix.generation
        with open(self.main, "a") as f:
            f.write(json.dumps(assistant("msg_3", 20, "claude-sonnet-5-5", [], usage(1, 15000, 0, 7))) + "\n")
            f.write('{"type": "assistant", "partial')  # writer mid-line: must not be consumed
        self.ix.refresh(force=True)
        self.assertGreater(self.ix.generation, gen)
        msgs = {m["id"]: m for m in self.ix.view().messages()}
        self.assertIn("msg_3", msgs)
        self.assertEqual(msgs["msg_1"]["output_tokens"], 120)  # not double-counted on re-read
        ctx = REGISTRY["context_health"]["collect"](self.ix.view(), {})
        self.assertEqual(ctx["totals"]["spikes"], 1)  # msg_3: 15k uncached
        self.assertEqual(ctx["totals"]["busts"], 1)   # msg_3: cache_read 0 after ~21.5k context


    def test_malformed_lines_do_not_wedge_index(self):
        with open(self.main, "a") as f:
            f.write("null\n[]\n" + json.dumps({"type": "assistant", "message": "oops"}) + "\n")
            f.write(json.dumps(assistant("msg_4", 30, "claude-opus-5-5", [], usage(1, 0, 0, 1))) + "\n")
        self.ix.refresh(force=True)
        self.assertIn("msg_4", {m["id"] for m in self.ix.view().messages()})
        self.assertEqual(sum(f.bad_lines for f in self.ix.files.values()), 3)

    def test_hook_command_with_brackets(self):
        write(self.main, [
            assistant("msg_5", 40, "claude-opus-5-5",
                      [{"type": "tool_use", "id": "tu_5", "name": "Bash", "input": {"command": "docker logs x"}}],
                      usage(1, 0, 0, 1)),
            {"type": "user", "timestamp": ts(41), "sessionId": SID, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "tu_5", "is_error": True,
                 "content": 'PreToolUse:Bash hook error: ["/h/hook.py --x [a]"]: Blocked noisy log. '
                            'Delegate this inspection to the `log-triager` subagent instead.'}]}}])
        self.ix.refresh(force=True)
        b = [c for c in self.ix.view().tool_calls() if c["id"] == "tu_5"][0]["result"]["hook_block"]
        self.assertEqual((b["hook"], b["routed_to"]), ("/h/hook.py --x [a]", "log-triager"))

    def test_hook_block_routed_to_a_plugin_agent(self):
        with open(self.proj / f"{SID}.jsonl", "a") as f:
            for d in (assistant("m9", 50, "claude-opus-5-5",
                                [{"type": "tool_use", "id": "tu_9", "name": "Bash", "input": {"command": "pytest"}}],
                                usage(1, 0, 0, 1)),
                      {"type": "user", "timestamp": ts(51), "sessionId": SID, "message": {"role": "user", "content": [
                          {"type": "tool_result", "tool_use_id": "tu_9", "is_error": True,
                           "content": 'PreToolUse:Bash hook error: ["python3"]: Blocked. Delegate to the '
                                      '`usage-saver:test-runner` subagent instead.'}]}}):
                f.write(json.dumps(d) + "\n")
        self.ix.refresh(force=True)
        b = [c for c in self.ix.view().tool_calls() if c["id"] == "tu_9"][0]["result"]["hook_block"]
        self.assertEqual(b["routed_to"], "usage-saver:test-runner")

    def test_subagent_uses_parent_project_after_cd(self):
        # Session launched in /tmp/proj; a later subagent starts in /tmp/proj/sub (the session cd'd).
        sub = self.proj / SID / "subagents" / "agent-cd1.jsonl"
        row = assistant("msg_cd", 50, "claude-haiku-5-5", [], usage(1, 0, 0, 1), agent=True)
        row["cwd"] = "/tmp/proj/sub"
        write(sub, [row])
        self.ix.refresh(force=True)
        projects = {m["project"] for m in self.ix.view().messages()}
        self.assertEqual(projects, {"/tmp/proj"})
        self.assertEqual(len(list(self.ix.view(project="/tmp/proj").messages())), 4)

    def test_rewritten_larger_file_is_reparsed(self):
        rows = [assistant(f"new_{i}", i, "claude-sonnet-5-5", [], usage(1, 0, 0, 1)) for i in range(20)]
        self.main.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.ix.refresh(force=True)
        main_ids = {m["id"] for m in self.ix.view().messages() if not m["is_subagent"]}
        self.assertEqual(main_ids, {f"new_{i}" for i in range(20)})


if __name__ == "__main__":
    unittest.main()
