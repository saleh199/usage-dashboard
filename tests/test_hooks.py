import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))

import ensure_dashboard  # noqa: E402

CASES = [  # (agent, command, blocked)
    ("", "tail -n 50 -F app.log", True), ("", "tail --follow app.log", True),
    ("", "tail -fn 20 x", True), ("", "tail -f app.log", True),
    ("", "tail -n 50 app.log", False), ("", "tail -n 5 file-foo.log", False),
    ("", "ls | tail -n 3", False), ("", "cat a.log | tail -n 20", False),
    ("", "journalctl -u nginx -n 200", True), ("", "log show --last 30m", True),
    ("", "aws --region eu-west-1 logs tail /app", True), ("", "aws s3 ls", False),
    ("", "gcloud --project x logging read q", True), ("", "podman logs web", True),
    ("", "docker logs web", True), ("", "kubectl logs pod", True),
    ("", "git log --oneline", False), ("", "echo blog show", False),
    ("", "go test ./...", True), ("", "pytest -q", False), ("", "python3 -m unittest", False),
    ("log-triager", "journalctl -u nginx -n 200", False), ("log-triager", "timeout 30 tail -F app.log", False),
    ("log-triager", "docker logs --tail 500 web", False), ("test-runner", "journalctl -n 5", True),
    ("test-runner", "go test ./...", False),
    ("usage-saver:log-triager", "docker logs web", False), ("usage-saver:test-runner", "go test ./...", False),
    ("usage-saver:code-explorer", "go test ./...", True),
]


def run(script, stdin=""):
    return subprocess.run([sys.executable, str(ROOT / "hooks" / script)], input=stdin, capture_output=True,
                          text=True)


class RoutingHookTests(unittest.TestCase):
    def test_cases(self):
        for agent, cmd, blocked in CASES:
            with self.subTest(agent=agent, cmd=cmd):
                p = run("route_noisy_bash.py", json.dumps({"agent_type": agent, "tool_input": {"command": cmd}}))
                self.assertEqual(p.returncode, 2 if blocked else 0, p.stderr)

    def test_a_flag_on_a_later_line_does_not_belong_to_tail(self):
        p = run("route_noisy_bash.py", json.dumps({"tool_input": {"command": "cat a | tail -n 5\ngrep -F x y"}}))
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_continued_line_is_still_the_same_tail(self):
        p = run("route_noisy_bash.py", json.dumps({"tool_input": {"command": "tail -n 50 \\\n  -f app.log"}}))
        self.assertEqual(p.returncode, 2, p.stderr)

    def test_block_message_names_the_plugin_agent(self):
        p = run("route_noisy_bash.py", json.dumps({"tool_input": {"command": "pytest"}}))
        self.assertIn("`usage-saver:test-runner` subagent", p.stderr)


class SessionRulesTests(unittest.TestCase):
    def test_rules_are_injected_within_the_hook_limit(self):
        out = json.loads(run("session_rules.py").stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("usage-saver:test-runner", out["additionalContext"])
        self.assertLess(len(out["additionalContext"]), 10_000)


class EnsureDashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"CLAUDE_PLUGIN_DATA": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def run_main(self, listening, health):
        with mock.patch.object(ensure_dashboard, "listening", return_value=listening), \
                mock.patch.object(ensure_dashboard, "health", return_value=health), \
                mock.patch.object(ensure_dashboard, "start") as start, \
                mock.patch.object(ensure_dashboard.os, "kill") as kill:
            ensure_dashboard.main()
        return start, kill

    def test_starts_when_the_port_is_free(self):
        start, kill = self.run_main(False, {})
        start.assert_called_once()
        kill.assert_not_called()

    def test_leaves_a_checkout_or_a_stranger_alone(self):
        for health in ({}, {"dedup_messages": 1, "pid": 1, "app_dir": "/somewhere/else", "version": "0.0.1"}):
            start, kill = self.run_main(True, health)
            start.assert_not_called()
            kill.assert_not_called()

    def install(self, version):
        root = self.cache / version
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": version}))
        return root

    def test_replace_path_stops_the_old_server_then_starts_the_new_one(self):
        new, old = self.install("0.2.0"), self.cache / "0.1.0"
        running = {"dedup_messages": 1, "pid": 4242, "app_dir": str(old), "version": "0.1.0"}
        outdated = ensure_dashboard.outdated
        for is_ours in (True, False):
            with mock.patch.object(ensure_dashboard, "outdated", lambda r: outdated(r, new)), \
                    mock.patch.object(ensure_dashboard, "runs_server", return_value=is_ours), \
                    mock.patch.object(ensure_dashboard.time, "sleep"):
                start, kill = self.run_main(True, running)
            if is_ours:
                kill.assert_called_once_with(4242, ensure_dashboard.signal.SIGTERM)
                start.assert_called_once()
            else:
                kill.assert_not_called()
                start.assert_not_called()

    def test_runs_server_rejects_bad_and_unrelated_pids(self):
        for pid in (-1, 0, 1, "12", None, os.getpid()):
            self.assertFalse(ensure_dashboard.runs_server(pid, "/nowhere"), pid)

    def test_runs_server_accepts_the_process_running_that_server(self):
        (self.cache / "server.py").write_text("import time\ntime.sleep(30)\n")
        proc = subprocess.Popen([sys.executable, str(self.cache / "server.py")])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.assertTrue(ensure_dashboard.runs_server(proc.pid, str(self.cache)))

    def test_replaces_only_an_older_sibling_install(self):
        new, old = self.install("0.2.0"), self.cache / "0.1.0"
        running = {"pid": 4242, "app_dir": str(old), "version": "0.1.0"}
        self.assertTrue(ensure_dashboard.outdated(running, new))
        self.assertFalse(ensure_dashboard.outdated({**running, "version": "0.3.0"}, new))
        self.assertFalse(ensure_dashboard.outdated({**running, "app_dir": str(new)}, new))
        self.assertFalse(ensure_dashboard.outdated({**running, "app_dir": str(self.cache / "worktree")}, new))


if __name__ == "__main__":
    unittest.main()
