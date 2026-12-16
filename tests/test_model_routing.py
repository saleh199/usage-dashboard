"""Routing status is judged against the model asked for when the run launched, not today's definition."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

from collectors import REGISTRY, model_routing
from collectors.transcript_index import TranscriptIndex

SID = "11111111-1111-1111-1111-111111111111"


class LaunchModelTests(unittest.TestCase):
    def status(self, defined, meta, ran):
        """Status of an agent defined as `defined` whose one run has `meta` and ran on model `ran`."""
        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "-p" / SID / "subagents" / "agent-a1.jsonl"
            sub.parent.mkdir(parents=True)
            sub.write_text(json.dumps({
                "type": "assistant", "sessionId": SID, "agentId": "a1", "timestamp": "2026-01-01T00:00:00Z",
                "message": {"id": "m1", "model": ran, "content": [],
                            "usage": {"input_tokens": 1, "output_tokens": 1}}}) + "\n")
            sub.with_name("agent-a1.meta.json").write_text(json.dumps({"agentType": "rev", **meta}))
            ix = TranscriptIndex(Path(tmp), min_refresh_interval=0)
            ix.refresh(force=True)
            defs = {"rev": {"model": defined, "family": defined, "path": ""}}
            with mock.patch.object(model_routing, "agent_definitions", return_value=defs):
                out = REGISTRY["model_routing"]["collect"](ix.view(), {})
            return out["agents"][0]["status"]

    def test_run_from_before_a_definition_change_is_ok(self):
        meta = {"model": "claude-haiku-5-5", "modelNotNamed": True}
        self.assertEqual(self.status("sonnet", meta, "claude-haiku-5-5"), "ok")

    def test_run_off_its_launch_model_is_a_mismatch(self):
        meta = {"model": "claude-sonnet-5-5", "modelNotNamed": True}
        self.assertEqual(self.status("sonnet", meta, "claude-haiku-5-5"), "mismatch")

    def test_caller_override_is_still_judged_against_the_definition(self):
        self.assertEqual(self.status("haiku", {"model": "opus"}, "claude-opus-5-5"), "mismatch")

    def test_no_launch_model_falls_back_to_the_definition(self):
        self.assertEqual(self.status("sonnet", {}, "claude-haiku-5-5"), "mismatch")


class PluginDefinitionTests(unittest.TestCase):
    def test_bundled_agents_are_keyed_by_their_plugin_name(self):
        defs = model_routing.agent_definitions()
        self.assertEqual(defs["usage-saver:test-runner"]["family"], "haiku")
        self.assertEqual(defs["usage-saver:diff-reviewer"]["family"], "sonnet")

    def test_runs_under_a_bare_name_are_judged_against_the_bundled_definition(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "-p" / SID / "subagents" / "agent-a1.jsonl"
            sub.parent.mkdir(parents=True)
            sub.write_text(json.dumps({
                "type": "assistant", "sessionId": SID, "agentId": "a1", "timestamp": "2026-01-01T00:00:00Z",
                "message": {"id": "m1", "model": "claude-sonnet-5-5", "content": [],
                            "usage": {"input_tokens": 1, "output_tokens": 1}}}) + "\n")
            sub.with_name("agent-a1.meta.json").write_text(json.dumps({"agentType": "test-runner"}))
            ix = TranscriptIndex(Path(tmp), min_refresh_interval=0)
            ix.refresh(force=True)
            defs = {"usage-saver:test-runner": {"model": "haiku", "family": "haiku", "path": ""}}
            with mock.patch.object(model_routing, "agent_definitions", return_value=defs):
                out = REGISTRY["model_routing"]["collect"](ix.view(), {})
        self.assertEqual({a["agent_type"]: a["status"] for a in out["agents"]}["test-runner"], "mismatch")


if __name__ == "__main__":
    unittest.main()
