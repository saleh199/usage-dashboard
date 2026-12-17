import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file
for name in ("USAGE_SAVER_NO_ROUTING", "USAGE_SAVER_NO_DASHBOARD"):
    os.environ.pop(name, None)  # a contributor's own opt-out must not break the suite

ROOT = Path(__file__).resolve().parent.parent / "plugin"
sys.path.insert(0, str(ROOT / "hooks"))

import ensure_claude_mem  # noqa: E402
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
    ("", "go test ./...", True), ("", "pytest -q", False), ("", "python3 -m unittest -q", False),
    ("", "python3 -m unittest", True), ("", "cd x && python -m unittest discover -s tests -v", True),
    ("test-runner", "python3 -m unittest discover", False),
    ("", "cat > mk.py <<'EOF'\ndocker logs web\nEOF", False),
    ("", "python3 - <<EOF\nprint(1); journalctl -n 5\nEOF", False),
    ("", "cat > run.sh <<-END\n\tpytest\n\tEND\necho ok", False),
    ("", "cat > f <<EOF\nx\nEOF\ncd a && docker logs web", True),
    ("", "bash <<EOF\ncd a; docker logs web\nEOF", True), ("", "ssh host <<EOF\ncd a; journalctl\nEOF", True),
    ("", "cd a\ndocker logs web", True), ("", "set -e\n  pytest", True), ("", "echo a\njournalctl -n 5", True),
    ("", "bash <<EOF\ndocker logs web\nEOF", True), ("", "cat > f <<EOF\nx\nEOF\ndocker logs web", True),
    ("", "# don't skip\ndocker logs web", True), ("", "echo \"it's\"\npytest", True),
    ("", "echo it\\'s\npytest", True), ("", "echo ${#x}\npytest", True),
    ("", "git commit -m \"fix\n\npytest now passes\"", False), ("", "echo 'a\ndocker logs web'", False),
    ("", "grep -n \\\n  pytest setup.cfg", False), ("", "ls # pytest\necho ok", False),
    ("", "docker \\\n  logs web", True),
    ("", "cat > f <<\\EOF\npytest\nEOF", False), ("", "cat > f <<'END-OF'\npytest\nEND-OF", False),
    ("", "cat > f <<EOF\n  EOF\npytest\nEOF", False),
    ("usage-saver:diff-reviewer", "python3 -m unittest -q", False),
    ("", "cat <<EOF\n$(docker logs web)\nEOF", True), ("", "cat <<'EOF'\n$(docker logs web)\nEOF", False),
    ("", "cat <<\\EOF\n$(docker logs web)\nEOF", False),
    ("", "ssh host \\\n <<EOF\ndocker logs web\nEOF", True),
    ("", "cat <<EOF | sh\ncd a && pytest\nEOF", True), ("", "echo $((1<<n))\ncd a && docker logs web", True),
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


class AgentTests(unittest.TestCase):
    def test_every_agent_is_told_to_leave_the_advisor_alone(self):
        for path in (ROOT / "agents").glob("*.md"):
            self.assertIn("Never call the `advisor` tool", path.read_text(), path.name)


class SessionRulesTests(unittest.TestCase):
    def test_rules_are_injected_within_the_hook_limit(self):
        out = json.loads(run("session_rules.py").stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("usage-saver:test-runner", out["additionalContext"])
        self.assertLess(len(out["additionalContext"]), 10_000)


class OptOutTests(unittest.TestCase):
    def hook(self, script, env, stdin=""):
        with mock.patch.dict(os.environ, env):
            return run(script, stdin)

    def test_routing_can_be_turned_off(self):
        stdin = json.dumps({"tool_input": {"command": "pytest"}})
        self.assertEqual(self.hook("route_noisy_bash.py", {"USAGE_SAVER_NO_ROUTING": "1"}, stdin).returncode, 0)
        for value in ("", "0"):
            self.assertEqual(self.hook("route_noisy_bash.py", {"USAGE_SAVER_NO_ROUTING": value}, stdin).returncode, 2)

    def test_the_routing_rules_go_with_it_but_the_advisor_rule_stays(self):
        p = self.hook("session_rules.py", {"USAGE_SAVER_NO_ROUTING": "1"})
        rules = json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("Subagent Routing", rules)
        self.assertNotIn("test-runner", rules)
        self.assertTrue(rules.startswith("# Advisor"))

    def test_the_dashboard_can_be_turned_off(self):
        with mock.patch.dict(os.environ, {"USAGE_SAVER_NO_DASHBOARD": "1"}), \
                mock.patch.object(ensure_dashboard, "listening") as listening, \
                mock.patch.object(ensure_dashboard, "start") as start:
            ensure_dashboard.main()
        listening.assert_not_called()
        start.assert_not_called()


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
                mock.patch.object(ensure_dashboard.os, "kill") as kill, \
                mock.patch.object(ensure_dashboard.time, "sleep"), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            ensure_dashboard.main()
        self.out = out.getvalue()
        return start, kill

    OURS = {"dedup_messages": 1, "pid": 1, "app_dir": "/somewhere/else", "version": "0.0.1"}

    def message(self):
        return json.loads(self.out)["systemMessage"] if self.out else None

    def test_announces_once_per_version(self):
        self.run_main(True, self.OURS)
        self.assertEqual(self.message(), "usage-saver: dashboard at http://127.0.0.1:8765/")
        self.run_main(True, self.OURS)
        self.assertIsNone(self.message())
        (self.cache / "announced").write_text("0.0.0")
        self.run_main(True, self.OURS)
        self.assertIsNotNone(self.message())

    def test_announces_a_server_it_just_started_on_the_configured_port(self):
        with mock.patch.dict(os.environ, {"USAGE_SAVER_PORT": "9100"}):
            self.run_main(False, self.OURS)
        self.assertIn("http://127.0.0.1:9100/", self.message())

    def test_silent_and_unmarked_when_the_dashboard_is_not_serving(self):
        for listening in (True, False):
            self.run_main(listening, {})
            self.assertIsNone(self.message())
            self.assertFalse((self.cache / "announced").exists())

    def test_a_slow_dashboard_cannot_outlast_the_hook_limit(self):
        clock = [0.0]

        def wait(seconds):
            clock[0] += seconds

        def slow_health(p, timeout=3):
            wait(timeout)
            return {}

        with mock.patch.object(ensure_dashboard, "health", slow_health), \
                mock.patch.object(ensure_dashboard.time, "sleep", wait), \
                mock.patch.object(ensure_dashboard.time, "monotonic", lambda: clock[0]):
            self.assertFalse(ensure_dashboard.wait_for_dashboard(8765, deadline=10.0))
        self.assertLessEqual(clock[0], 10.0)
        groups = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["SessionStart"]
        limit = next(h["timeout"] for g in groups for h in g["hooks"] if h["args"][0].endswith("ensure_dashboard.py"))
        self.assertLess(ensure_dashboard.BUDGET, limit)

    def test_an_unusable_marker_does_not_fail_the_session(self):
        (self.cache / "announced").mkdir()
        self.run_main(True, self.OURS)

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

    def test_replaces_a_flat_server_from_a_released_version(self):
        new = self.install("0.5.0")
        running = {"pid": 4242, "app_dir": str(self.cache / "0.2.0"), "version": "0.2.0"}
        self.assertTrue(ensure_dashboard.outdated(running, new))

    def test_replaces_an_older_nested_server_but_not_a_newer_one(self):
        old, new = self.install("0.5.0"), self.install("0.5.1")
        running = {"pid": 4242, "app_dir": str(old / "dashboard"), "version": "0.5.0"}
        self.assertTrue(ensure_dashboard.outdated(running, new))
        self.assertFalse(ensure_dashboard.outdated(running, self.install("0.4.1")))
        self.assertFalse(ensure_dashboard.outdated(running, old))

    def test_leaves_a_checkouts_nested_server_alone(self):
        new = self.install("0.5.0")
        running = {"pid": 4242, "app_dir": str(self.cache / "plugin" / "dashboard"), "version": "0.1.0"}
        self.assertFalse(ensure_dashboard.outdated(running, new))

    def test_start_runs_a_server_that_exists(self):
        with mock.patch.object(ensure_dashboard.subprocess, "Popen") as popen:
            ensure_dashboard.start(8799, None)
        self.assertTrue(Path(popen.call_args[0][0][2]).is_file())
        self.assertTrue(Path(popen.call_args[1]["cwd"]).is_dir())


class EnsureClaudeMemTests(unittest.TestCase):
    def check(self, listing, install=(0, "", ""), which="/bin/claude"):
        calls = []

        def fake(cmd, **kwargs):
            calls.append(cmd[1:])
            result = listing if cmd[1:3] == ["plugin", "list"] else install
            if isinstance(result, Exception):
                raise result
            return subprocess.CompletedProcess(cmd, *result)

        with mock.patch.object(ensure_claude_mem.shutil, "which", return_value=which), \
                mock.patch.object(ensure_claude_mem.subprocess, "run", fake):
            return ensure_claude_mem.check(), [c for c in calls if c[:2] == ["plugin", "install"]]

    def listing(self, *plugins):
        return 0, json.dumps([{"id": i, "enabled": e} for i, e in plugins]), ""

    def test_missing_is_installed_and_announced(self):
        message, installs = self.check(self.listing(("superpowers@x", True)))
        self.assertEqual(installs, [["plugin", "install", "claude-mem", "--marketplace", "thedotmack/claude-mem",
                                     "--scope", "user"]])
        self.assertIn("claude-mem was missing, so I installed it. Restart Claude Code to activate it.", message)

    def test_a_failed_install_gives_the_reason_and_the_command(self):
        for install, reason in (((1, "", "no network"), "no network"), ((1, "clone failed", ""), "clone failed"),
                                ((3, "", ""), "exit code 3"),
                                (subprocess.TimeoutExpired("claude", 90), "timed out"),
                                (OSError("boom"), "boom")):
            message, _ = self.check(self.listing(), install)
            self.assertIn(reason, message)
            self.assertIn("claude plugin install claude-mem --marketplace thedotmack/claude-mem", message)

    def test_disabled_is_only_warned_about(self):
        message, installs = self.check(self.listing(("claude-mem@thedotmack", False)))
        self.assertEqual(installs, [])
        self.assertIn("claude-mem is disabled", message)
        self.assertIn("claude plugin enable claude-mem@thedotmack", message)

    def test_any_enabled_copy_is_silent(self):
        listing = self.listing(("claude-mem@thedotmack", False), ("claude-mem@other", True))
        self.assertEqual(self.check(listing), (None, []))

    def test_never_installs_on_a_guess(self):
        for listing in ((1, "[]", "err"), (0, "not json", ""), (0, "{}", ""), (0, "[1]", ""),
                        subprocess.TimeoutExpired("claude", 15), OSError("boom")):
            self.assertEqual(self.check(listing), (None, []), listing)
        self.assertEqual(self.check(self.listing(), which=None), (None, []))

    def group(self):
        groups = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["SessionStart"]
        return next((g, h) for g in groups for h in g["hooks"] if h["args"][0].endswith("ensure_claude_mem.py"))

    def test_runs_at_startup_only(self):
        self.assertEqual(self.group()[0].get("matcher"), "startup")

    def test_the_hook_limit_covers_every_timeout(self):
        limit = self.group()[1]["timeout"]
        self.assertGreater(limit, 2 * ensure_claude_mem.LIST_TIMEOUT + ensure_claude_mem.INSTALL_TIMEOUT)

    def test_a_failure_after_another_session_installed_it_is_not_reported(self):
        listings = iter([self.listing(), self.listing(("claude-mem@thedotmack", True))])

        def fake(cmd, **kwargs):
            result = next(listings) if cmd[1:3] == ["plugin", "list"] else (1, "", "already exists")
            return subprocess.CompletedProcess(cmd, *result)

        with mock.patch.object(ensure_claude_mem.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(ensure_claude_mem.subprocess, "run", fake):
            message = ensure_claude_mem.check()
        self.assertIn("Restart Claude Code", message)
        self.assertNotIn("failed", message)


if __name__ == "__main__":
    unittest.main()
