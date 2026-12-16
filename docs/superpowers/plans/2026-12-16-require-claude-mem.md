# Require claude-mem Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Install claude-mem at session start when it's missing, and tell the user.

**Architecture:** A third SessionStart hook asks `claude plugin list --json`, installs if there is no claude-mem, and
reports through `systemMessage`. It never fails a session.

**Tech Stack:** Python 3 stdlib, `unittest`, the `claude` CLI (2.1.348 checked).

**Spec:** `docs/superpowers/specs/2026-12-16-require-claude-mem-design.md`

## Global Constraints

- Python 3.9+, stdlib only.
- Install command: `claude plugin install claude-mem --marketplace thedotmack/claude-mem --scope user`
- Missing: install and warn. Disabled: warn only. Enabled: silent. `claude` not found or list unreadable: do nothing.
- The hook always exits 0.
- Release version `0.3.0`.
- Commits: author saleh.saiid@gmail.com, no co-author trailer. Work on branch `require-claude-mem`.

## Review Focus

- List output that exits non-zero, isn't JSON, or isn't a list: nothing is installed.
- Several claude-mem entries (user and project scope, or another marketplace), any one enabled: silent.
- The install hangs: it times out inside the hook's limit and the user still gets the manual command.
- The install fails with no stderr: the warning still gives a reason and the command.

---

### Task 1: The session-start check

**Files:**
- Create: `hooks/ensure_claude_mem.py`
- Modify: `hooks/hooks.json`
- Test: `tests/test_hooks.py`

**Interfaces:**
- Produces: `check() -> Optional[str]` (the warning, or None); `main() -> None` prints
  `{"systemMessage": <warning>}` when `check()` returns one, else nothing.
- Constants: `INSTALL` (the argument list after `claude`), `LIST_TIMEOUT = 15`, `INSTALL_TIMEOUT = 90`.

- [ ] **Step 1: Write the failing tests** in `tests/test_hooks.py` (add `import ensure_claude_mem`)

```python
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

    def test_the_hook_limit_covers_both_timeouts(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["SessionStart"][0]["hooks"]
        limit = next(h["timeout"] for h in hooks if h["args"][0].endswith("ensure_claude_mem.py"))
        self.assertGreater(limit, ensure_claude_mem.LIST_TIMEOUT + ensure_claude_mem.INSTALL_TIMEOUT)
```

- [ ] **Step 2: Run** `python3 -m unittest tests.test_hooks -v`. Expected: ERROR, no module `ensure_claude_mem`.
- [ ] **Step 3: Implement** `hooks/ensure_claude_mem.py`. Run the CLI found by `shutil.which("claude")` with
  `capture_output=True, text=True, stdin=subprocess.DEVNULL`. Match ids with `startswith("claude-mem@")`.
  The failure reason is stderr, else stdout, else `exit code N`. Every message starts with `usage-saver: `.
  Wrap `main()` in the same catch-all as `ensure_dashboard.py`.
- [ ] **Step 4: Register** it as the third SessionStart hook in `hooks/hooks.json`, `"timeout": 120`.
- [ ] **Step 5: Run** `python3 -m unittest discover -s tests -v`. Expected: OK.
- [ ] **Step 6: Commit** the hook, `hooks.json`, tests, spec and this plan.

### Task 2: Docs and release

**Files:**
- Modify: `README.md` (section "Install as a plugin"), `.claude-plugin/plugin.json`, `CLAUDE.md` (hook list)

- [ ] **Step 1:** In the README's "It adds" list, say a SessionStart check installs claude-mem if it's missing
  (from `thedotmack/claude-mem`, user scope) and only warns if it's disabled. State that claude-mem records
  sessions and makes its own model calls, which count against usage.
- [ ] **Step 2:** In `CLAUDE.md`, add "claude-mem install check" to the `hooks/` description.
- [ ] **Step 3:** Set `"version": "0.3.0"` in `plugin.json`.
- [ ] **Step 4: Verify the real list path** with `python3 hooks/ensure_claude_mem.py`. Expected here (claude-mem
  enabled): no output, exit 0. The install path is covered by tests only; uninstalling claude-mem to try it is
  the user's call.
- [ ] **Step 5: Run** the full suite, then **commit**.
