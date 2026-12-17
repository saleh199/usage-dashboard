"""The PreToolUse hook that hands the session digest to the usage-saver:advisor subagent."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugin"
sys.path.insert(0, str(ROOT / "hooks"))
import advisor_digest  # noqa: E402


def user(text, **extra):
    return {"type": "user", "message": {"content": text}, **extra}


def said(*blocks, **extra):
    return {"type": "assistant", "message": {"content": list(blocks)}, **extra}


def text(t):
    return {"type": "text", "text": t}


def call(name, **args):
    return {"type": "tool_use", "name": name, "input": args}


def result(content, error=False):
    return user([{"type": "tool_result", "content": content, "is_error": error}])


class Base(unittest.TestCase):
    def transcript(self, *lines):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "s.jsonl"
        p.write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines), encoding="utf-8")
        return str(p)


class DigestTests(Base):
    def test_keeps_the_conversation_calls_and_results(self):
        out = advisor_digest.digest(self.transcript(
            user("fix the bug"), said(text("Looking."), call("Read", file_path="/a.py")),
            result([{"type": "text", "text": "def f(): pass"}]), result("boom", error=True),
            {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                                                  "prompt": "also the other one"}}))
        self.assertEqual(out.splitlines(), [
            "USER: fix the bug", "CLAUDE: Looking.", 'CALL: Read {"file_path": "/a.py"}',
            "RESULT: def f(): pass", "ERROR: boom", "USER: also the other one"])

    def test_skips_subagent_lines_thinking_meta_and_bad_lines(self):
        out = advisor_digest.digest(self.transcript(
            "not json", "[1]", user("injected", isMeta=True), user("sub", isSidechain=True),
            said({"type": "thinking", "thinking": "hmm"}), user("real")))
        self.assertEqual(out, "USER: real")

    def test_long_items_are_cut(self):
        out = advisor_digest.digest(self.transcript(result("r" * 5000)))
        self.assertLess(len(out), 500)
        self.assertTrue(out.endswith("[cut]"))

    def test_starts_at_the_last_compaction(self):
        out = advisor_digest.digest(self.transcript(
            user("old"), {"type": "system", "subtype": "compact_boundary"},
            user("what happened before", isCompactSummary=True), user("new")))
        self.assertEqual(out.splitlines(), ["SUMMARY: what happened before", "USER: new"])

    def test_compaction_keeps_the_messages_it_preserved(self):
        out = advisor_digest.digest(self.transcript(
            user("old", uuid="u1"), user("recent", uuid="u2"),
            {"type": "system", "subtype": "compact_boundary",
             "compactMetadata": {"preservedMessages": {"uuids": ["u2"]}}},
            user("earlier work", isCompactSummary=True), user("new")))
        self.assertEqual(out.splitlines(), ["SUMMARY: earlier work", "USER: recent", "USER: new"])

    def test_only_what_the_user_typed_is_labelled_user(self):
        report = ("Another Claude session sent a message:\n<agent-message from=\"a1\">\n[Subagent hand-back] "
                  + "preamble " * 60 + "The report follows:\n  Verdict: broken")
        queued = {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                                                       "isMeta": True, "origin": {"kind": "peer"}, "prompt": report}}
        out = advisor_digest.digest(self.transcript(
            queued, user(report, isMeta=True, origin={"kind": "peer"}),
            user("<task-notification>done</task-notification>", origin={"kind": "task-notification"}),
            user("<command-name>/clear</command-name>"), user("<local-command-stdout>ok</local-command-stdout>"),
            user("<command-message>ship</command-message>", origin={"kind": "human"})))
        self.assertEqual(out.splitlines(), [
            "AGENT: Verdict: broken", "AGENT: Verdict: broken",
            "AGENT: <task-notification>done</task-notification>", "USER: <command-message>ship</command-message>"])

    def test_a_subagent_report_in_a_tool_result_survives_the_cut(self):
        out = advisor_digest.digest(self.transcript(
            result("[Subagent hand-back] " + "preamble " * 60 + "The report follows:\n  Verdict: broken")))
        self.assertEqual(out, "AGENT: Verdict: broken")

    def test_over_the_cap_old_results_go_first_and_user_messages_last(self):
        lines = [user("the goal")]
        for i in range(400):
            lines += [said(call("Bash", command=f"step-{i}")), result(f"out-{i} " + "x" * 290)]
        out = advisor_digest.digest(self.transcript(*lines))
        self.assertLessEqual(len(out), advisor_digest.MAX_CHARS)
        self.assertIn("USER: the goal", out)
        self.assertIn("step-0\"", out)
        self.assertNotIn("out-0 ", out)
        self.assertIn("out-399 ", out)
        self.assertIn("left out", out)

    def test_the_cap_holds_when_everything_is_a_user_message(self):
        out = advisor_digest.digest(self.transcript(*[user(f"m{i} " + "y" * 2900) for i in range(60)]))
        self.assertLessEqual(len(out), advisor_digest.MAX_CHARS)
        self.assertIn("m59 ", out)
        self.assertNotIn("m0 ", out)


class HookTests(Base):
    def run_hook(self, stdin):
        p = subprocess.run([sys.executable, str(ROOT / "hooks" / "advisor_digest.py")], input=stdin,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def payload(self, agent, path):
        return json.dumps({"transcript_path": path, "tool_input": {
            "subagent_type": agent, "prompt": "Which design?", "description": "ask"}})

    def test_appends_the_digest_and_keeps_the_rest_of_the_input(self):
        out = json.loads(self.run_hook(self.payload("usage-saver:advisor", self.transcript(user("hello")))))
        h = out["hookSpecificOutput"]
        self.assertEqual((h["hookEventName"], h["permissionDecision"]), ("PreToolUse", "allow"))
        self.assertEqual(h["updatedInput"]["description"], "ask")
        self.assertTrue(h["updatedInput"]["prompt"].startswith("Which design?"))
        self.assertIn("USER: hello", h["updatedInput"]["prompt"])

    def test_says_nothing_for_other_agents_or_on_any_problem(self):
        path = self.transcript(user("hello"))
        for stdin in (self.payload("usage-saver:code-explorer", path), self.payload("Explore", path),
                      self.payload("usage-saver:advisor", "/no/such/file"),
                      self.payload("usage-saver:advisor", self.transcript()), "junk", "[]", "{}"):
            self.assertEqual(self.run_hook(stdin), "", stdin)


if __name__ == "__main__":
    unittest.main()
