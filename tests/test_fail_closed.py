"""CH-40: the guard asks when it cannot check. Bad hook input, a crash anywhere, and running out
of the one overall deadline answer "ask" for Bash, Read and Edit (Claude Code would let the call
through before Claude Code 2.1.295; from 2.1.295 the plugin's hooks set onFailure: block, so such
a call is blocked); the Notification hook only warns. Read/Edit paths and the Bash credential pass
fold letter case on a case-insensitive file system.
Run: python3 -m unittest tests.test_fail_closed"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "hooks", "scripts")
GUARD = os.path.join(SCRIPTS, "guard.py")
HOOKS_JSON = os.path.join(HERE, "..", "hooks", "hooks.json")
sys.path.insert(0, SCRIPTS)
import bash_rules  # noqa: E402
import harness_config  # noqa: E402
import shell_check  # noqa: E402

GIT = shutil.which("git")
# The answer must come before Claude Code's hook timeout; the deadline plus the watchdog's grace,
# plus process start-up and a margin for a loaded machine.
IN_TIME = 7 + 0.5 + 1.5


def base_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    env.update(extra or {})
    return env


def start_guard(mode, payload=None, raw=None, env=None):
    text = raw if raw is not None else json.dumps(payload)
    proc = subprocess.Popen([sys.executable, "-I", GUARD, mode], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=base_env(env))
    return proc, text


def finish(started, timeout=30):
    """(decision, stdout JSON or None, stderr, seconds) of a started guard."""
    proc, text = started
    begin = time.monotonic()
    try:
        out, err = proc.communicate(text, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise AssertionError(f"the guard did not answer within {timeout} s")
    seconds = time.monotonic() - begin
    if proc.returncode == 2:
        return "block", None, err, seconds
    if proc.returncode != 0:
        raise AssertionError(f"unexpected exit {proc.returncode}: {err}")
    if not out.strip():
        return "allow", None, err, seconds
    answer = json.loads(out)  # exactly one JSON object
    return (answer.get("hookSpecificOutput", {}).get("permissionDecision", "allow"), answer, err,
            seconds)


def guard(mode, payload=None, raw=None, env=None):
    return finish(start_guard(mode, payload, raw, env))


def case_insensitive(folder):
    """Probe the file system: create a file, then look for its upper-case name."""
    probe = os.path.join(folder, "case-probe-ch40")
    open(probe, "w").close()
    try:
        return os.path.exists(os.path.join(folder, "CASE-PROBE-CH40"))
    finally:
        os.remove(probe)


class TempProject(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cwd = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(self.cwd, ".claude"))
        self.markers = os.path.join(self.tmp, "markers")  # TMPDIR for the guard: fresh markers
        os.makedirs(self.markers)
        self.env = {"TMPDIR": self.markers}

    def write(self, rel, text):
        path = os.path.join(self.cwd, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path


TOOL_INPUTS = {"bash": {"command": "ls"}, "read": {"file_path": "README.md"},
               "edit": {"file_path": "a.txt", "old_string": "a", "new_string": "b"}}


class BadInputTests(TempProject):
    def test_bad_input_asks(self):
        for mode in ("bash", "read", "edit"):
            for raw in ("", "{not json", "[1, 2]", '"text"', "5", "null"):
                with self.subTest(mode=mode, raw=raw):
                    got, answer, _, seconds = guard(mode, raw=raw, env=self.env)
                    self.assertEqual(got, "ask")
                    reason = answer["hookSpecificOutput"]["permissionDecisionReason"]
                    self.assertIn("hook input", reason)
                    self.assertIn("not checked", reason)
                    self.assertLess(seconds, IN_TIME)

    def test_bad_input_only_warns_for_notifications(self):
        for raw in ("{not json", "[1, 2]"):
            with self.subTest(raw=raw):
                got, answer, _, _ = guard("notify", raw=raw, env=self.env)
                self.assertEqual(got, "allow")
                self.assertIn("hook input", answer["systemMessage"])
                self.assertNotIn("hookSpecificOutput", answer)


class CrashTests(TempProject):
    """Real crashes, reached through odd but readable input."""

    def test_a_crash_in_each_guarded_mode_asks(self):
        cases = [
            ("edit", {"tool_input": {"file_path": "t.py", "edits": ["bad"]}, "cwd": self.cwd}),
            # CH-44: a tool_input that is not an object ("ls") or a file_path that is not a
            # string (7) no longer reaches a crash: it asks as bad hook input
            # (test_unchecked_cases.ToolInputShapeTests). CH-45: so does a cwd that is not a
            # string (5), which crashed every mode (test_interpreter_code.HookInputTests).
            # InjectedCrashTests below crash each mode in process.
        ]
        for mode, payload in cases:
            with self.subTest(mode=mode, payload=payload):
                got, answer, _, _ = guard(mode, payload, env=self.env)
                self.assertEqual(got, "ask")
                self.assertIn("hook crashed", answer["hookSpecificOutput"][
                    "permissionDecisionReason"])
                self.assertIn("hook crashed", answer["systemMessage"])

    def test_a_crash_in_the_notification_hook_only_warns(self):
        got, answer, _, _ = guard("notify", {"message": "hi", "cwd": 5}, env=self.env)
        self.assertEqual(got, "allow")
        # The bad cwd is reported either way: on macOS a later step also crashes ("hook
        # crashed"); on Linux only the config loader's warning names it. Never an ask or block.
        self.assertIn("not int", answer["systemMessage"])
        self.assertNotIn("hookSpecificOutput", answer)


class InjectedCrashTests(TempProject):
    """A crash injected into each mode's guard, in this process (guard.main as the hook runs it)."""

    def main(self, mode, patch_name, effect, payload=None):
        import guard as g
        payload = payload or {"tool_input": TOOL_INPUTS.get(mode, {}), "cwd": self.cwd}
        out = io.StringIO()
        with mock.patch.object(g, patch_name, side_effect=effect), \
                mock.patch.object(g.sys, "argv", ["guard.py", mode]), \
                mock.patch.object(g.sys, "stdin", io.StringIO(json.dumps(payload))), \
                mock.patch.object(g, "ANSWERED", False), mock.patch.object(g, "MODE", ""), \
                mock.patch.object(g, "CONFIG_WARNING", ""), \
                mock.patch.object(g.tempfile, "tempdir", self.markers), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            g.main(start=time.monotonic())
        self.assertIsNone(g.WATCHDOG)  # main() stops its watchdog on the way out
        self.assertIsNone(bash_rules.DEADLINE)  # and leaves no deadline behind
        text = out.getvalue()
        return cm.exception.code, (json.loads(text) if text.strip() else None)

    def test_each_guarded_mode_asks(self):
        for mode, name in (("bash", "guard_bash"), ("read", "guard_read"), ("edit", "guard_edit")):
            for effect in (RuntimeError("boom"), KeyError("k"), RecursionError(),
                           KeyboardInterrupt()):
                with self.subTest(mode=mode, effect=type(effect).__name__):
                    code, answer = self.main(mode, name, effect)
                    self.assertEqual(code, 0)
                    self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "ask")
                    self.assertIn("hook crashed", answer["systemMessage"])

    def test_a_crash_while_loading_the_config_asks(self):
        code, answer = self.main("bash", "load_config", OSError("disk"))
        self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_an_exit_nobody_answered_asks(self):
        for effect in (SystemExit(1), SystemExit("text"), SystemExit(0), SystemExit(None)):
            with self.subTest(code=effect.code):
                code, answer = self.main("bash", "guard_bash", effect)
                self.assertEqual(code, 0)
                self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "ask")
                self.assertIn("before an answer", answer["systemMessage"])

    def test_an_unanswered_exit_2_stays_a_block(self):
        code, answer = self.main("bash", "guard_bash", SystemExit(2))
        self.assertEqual(code, 2)
        self.assertIsNone(answer)

    def test_notification_crash_only_warns(self):
        code, answer = self.main("notify", "notify", RuntimeError("boom"),
                                 payload={"message": "x", "cwd": self.cwd})
        self.assertEqual(code, 0)
        self.assertIn("hook crashed", answer["systemMessage"])
        self.assertNotIn("hookSpecificOutput", answer)

    def test_healthy_calls_still_decide_as_before(self):
        import guard as g
        for mode, tool_input, expected in (
                ("bash", {"command": "ls"}, None),
                ("read", {"file_path": "README.md"}, None),
                ("bash", {"command": "git push origin HEAD"}, "ask")):
            with self.subTest(mode=mode, tool_input=tool_input):
                out = io.StringIO()
                payload = {"tool_input": tool_input, "cwd": self.cwd}
                with mock.patch.object(g.sys, "argv", ["guard.py", mode]), \
                        mock.patch.object(g.sys, "stdin", io.StringIO(json.dumps(payload))), \
                        mock.patch.object(g, "ANSWERED", False), \
                        mock.patch.object(g, "CONFIG_WARNING", ""), \
                        mock.patch.object(g.tempfile, "tempdir", self.markers), \
                        contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as cm:
                    g.main(start=time.monotonic())
                self.assertEqual(cm.exception.code, 0)
                text = out.getvalue().strip()
                got = json.loads(text)["hookSpecificOutput"]["permissionDecision"] if text else None
                self.assertEqual(got, expected)

    def test_block_still_exits_2(self):
        import guard as g
        payload = {"tool_input": {"file_path": ".env"}, "cwd": self.cwd}
        with mock.patch.object(g.sys, "argv", ["guard.py", "read"]), \
                mock.patch.object(g.sys, "stdin", io.StringIO(json.dumps(payload))), \
                mock.patch.object(g, "ANSWERED", False), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            g.main(start=time.monotonic())
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(out.getvalue(), "")


def fake_git(folder, seconds):
    """A `git` that waits, then runs the real one (a slow disk, network folder or hook)."""
    os.makedirs(folder)
    path = os.path.join(folder, "git")
    with open(path, "w") as f:
        f.write(f"#!/bin/sh\nsleep {seconds}\nexec '{GIT}' \"$@\"\n")
    os.chmod(path, 0o755)
    return folder


@unittest.skipUnless(GIT and os.name == "posix", "needs git and a POSIX shell")
class SlowGitTests(TempProject):
    def setUp(self):
        super().setUp()
        self.write(".claude/harness.json", json.dumps({"pushPolicy": "allow"}))
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "t"]):
            subprocess.run([GIT, "-C", self.cwd, "-c", "user.name=t", "-c",
                            "user.email=t@example.invalid", *args], check=True,
                           capture_output=True, env=base_env(), timeout=20)
        for name in ("d1", "d2", "d3", "d4"):
            os.makedirs(os.path.join(self.cwd, name))
        # 1.3 s a call: each step stays inside its own limit (push policy: 2 calls in 3 s; a
        # worktree count: 2 s; the commit: 3 s), but together they need about 10.4 s.
        self.bin = fake_git(os.path.join(self.tmp, "bin"), 1.3)

    def test_slow_git_under_allow_asks_within_the_deadline(self):
        # Base: allow after about 10.4 s (push policy 2 git calls, 4 worktree counts, the
        # commit's 2 git calls), past the 10 s hook timeout, which Claude Code treats as allow
        # (before Claude Code 2.1.295; from 2.1.295 the plugin's hooks set onFailure: block, so
        # such a call is blocked).
        cmd = ("git push origin HEAD && git -C d1 stash && git -C d2 stash && git -C d3 stash "
               "&& git -C d4 stash && git commit -m x")
        env = dict(self.env, PATH=self.bin + os.pathsep + os.environ.get("PATH", ""))
        got, answer, _, seconds = guard("bash", {"tool_input": {"command": cmd}, "cwd": self.cwd},
                                        env=env)
        self.assertEqual(got, "ask")
        self.assertLess(seconds, IN_TIME)

    def test_commit_check_git_slower_than_its_own_limit_asks(self):
        # Base: the commit check's own 3 s ran out, it added a notice and the call passed.
        slow = fake_git(os.path.join(self.tmp, "slowbin"), 4)
        env = dict(self.env, PATH=slow + os.pathsep + os.environ.get("PATH", ""))
        got, answer, _, seconds = guard("bash", {"tool_input": {"command": "git commit -m x"},
                                                 "cwd": self.cwd}, env=env)
        self.assertEqual(got, "ask")
        self.assertIn("could not check staged files",
                      answer["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertLess(seconds, IN_TIME)

    def test_fast_git_under_allow_still_allows(self):
        cmd = "git push origin HEAD"
        got, _, _, _ = guard("bash", {"tool_input": {"command": cmd}, "cwd": self.cwd},
                             env=self.env)
        self.assertEqual(got, "allow")


@unittest.skipUnless(hasattr(os, "mkfifo"), "needs mkfifo")
class HangTests(TempProject):
    """A read that never returns (a FIFO in place of a file) has no timeout of its own: the
    watchdog answers "ask" before the hook timeout."""

    def test_a_hang_in_each_guarded_mode_asks_in_time(self):
        os.mkfifo(os.path.join(self.cwd, ".claude", "harness.json"))
        # CH-44: a Write over a FIFO no longer hangs (it asks at once, "not a regular file";
        # test_unchecked_cases.NonRegularWriteTests), so the edit case hangs on the config too.
        started = [
            start_guard("bash", {"tool_input": {"command": "ls"}, "cwd": self.cwd}, env=self.env),
            start_guard("read", {"tool_input": {"file_path": "README.md"}, "cwd": self.cwd},
                        env=self.env),
            start_guard("edit", {"tool_input": {"file_path": "a.txt", "old_string": "a",
                                                "new_string": "b"}, "cwd": self.cwd},
                        env=self.env),
        ]
        for mode, s in zip(("bash", "read", "edit"), started):
            with self.subTest(mode=mode):
                got, answer, _, seconds = finish(s, timeout=20)
                self.assertEqual(got, "ask")
                self.assertIn("did not finish within", answer["hookSpecificOutput"][
                    "permissionDecisionReason"])
                self.assertLess(seconds, IN_TIME)


class LargeWriteTests(TempProject):
    """A Write over a very large file: reading and scanning it would hold the interpreter past the
    hook timeout (no deadline or watchdog can answer), so it asks without reading."""

    def sparse(self, name, size):
        path = os.path.join(self.cwd, name)
        with open(path, "wb") as f:
            f.truncate(size)  # a sparse file: no data written
        return path

    def write_call(self, path):
        return guard("edit", {"tool_input": {"file_path": path, "content": "x\n"},
                              "cwd": self.cwd}, env=self.env)

    def test_write_over_a_huge_file_asks_without_reading_it(self):
        path = self.sparse("big.txt", 64 * 1024 * 1024)
        self.assertGreater(os.path.getsize(path), 8 * 1024 * 1024)  # guard.WRITE_READ_CAP
        got, answer, _, seconds = self.write_call(path)
        self.assertEqual(got, "ask")
        self.assertIn("too large to check", answer["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertLess(seconds, 3)

    def test_write_under_the_cap_is_still_checked(self):
        path = self.sparse("mid.txt", 1024 * 1024)
        self.assertEqual(self.write_call(path)[0], "allow")
        with open(path, "w") as f:
            f.write("x\n")
        got = guard("edit", {"tool_input": {"file_path": path, "content": "@unittest.skip\n"},
                             "cwd": self.cwd}, env=self.env)[0]
        self.assertEqual(got, "ask")  # the weakening check still runs

    def test_new_file_and_edit_are_not_capped(self):
        self.sparse("big2.txt", 64 * 1024 * 1024)
        got = guard("edit", {"tool_input": {"file_path": "big2.txt", "old_string": "a",
                                            "new_string": "b"}, "cwd": self.cwd}, env=self.env)[0]
        self.assertEqual(got, "allow")  # an Edit does not read the file
        self.assertEqual(self.write_call(os.path.join(self.cwd, "new.txt"))[0], "allow")


class SharedDeadlineTests(TempProject):
    """Every pass takes its time from the one overall deadline (bash_rules.DEADLINE)."""

    def with_deadline(self, seconds_from_now):
        patcher = mock.patch.object(bash_rules, "DEADLINE", time.monotonic() + seconds_from_now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cfg(self, **extra):
        return dict(harness_config.DEFAULTS, **extra)

    def test_write_cap(self):
        import guard as g
        self.assertEqual(g.WRITE_READ_CAP, 8 * 1024 * 1024)

    def test_defaults_fit_under_the_hook_timeout(self):
        import guard as g
        self.assertEqual(bash_rules.GUARD_SECONDS, 7)
        with open(HOOKS_JSON) as f:
            hooks = json.load(f)["hooks"]["PreToolUse"]
        for entry in hooks:
            for hook in entry["hooks"]:
                self.assertGreaterEqual(hook["timeout"],
                                        bash_rules.GUARD_SECONDS + g.WATCHDOG_GRACE + 2)

    def test_no_deadline_keeps_each_step_limit(self):
        self.assertIsNone(bash_rules.DEADLINE)
        self.assertEqual(bash_rules.seconds_left(4), 4)
        self.assertFalse(bash_rules.out_of_time())

    def test_steps_are_cut_to_the_deadline(self):
        self.with_deadline(0.5)
        self.assertLessEqual(bash_rules.seconds_left(4), 0.5)
        self.assertLessEqual(bash_rules.step_timeout(time.monotonic() + 3), 0.5)
        self.assertLessEqual(bash_rules.step_timeout(time.monotonic() - 1, 0.1), 0.5)
        shell = bash_rules.within_deadline(bash_rules.ShellCheck({}, self.cwd, []))
        self.assertLessEqual(shell.deadline, bash_rules.DEADLINE)

    def test_no_time_left_means_cannot_tell(self):
        self.with_deadline(-1)
        with self.assertRaises(subprocess.TimeoutExpired):
            bash_rules.step_timeout(time.monotonic() + 3, 0.1)
        with mock.patch.object(bash_rules.subprocess, "run",
                               side_effect=AssertionError("ran a process with no time left")):
            self.assertIsNone(bash_rules.worktree_count(self.cwd))
            self.assertIsNone(bash_rules.other_build_running())
            self.assertTrue(bash_rules.push_policy_files_changed(self.cwd))

    def test_every_bash_check_asks_once_out_of_time(self):
        self.with_deadline(-1)
        for cmd in ("ls", "git status", "cat README.md", "git push origin HEAD",
                    "git commit -m x", "cat " + " ".join(f"x{i}" for i in range(500))):
            for policy in ("ask", "allow"):
                with self.subTest(cmd=cmd[:40], policy=policy):
                    result = bash_rules.check(cmd, self.cfg(pushPolicy=policy), self.cwd, [])
                    self.assertEqual(result[0], "ask")

    def test_a_credential_read_out_of_time_does_not_pass(self):
        self.with_deadline(-1)
        self.assertIn(bash_rules.check("cat .env", self.cfg(), self.cwd, [])[0], ("ask", "block"))

    def test_a_commit_check_cut_short_asks(self):
        # Base: git timing out in the commit check only added a notice, and the call passed.
        def slow(*args, **kwargs):  # like subprocess.run: raises once the timeout has passed
            time.sleep((kwargs.get("timeout") or 0) + 0.05)
            raise subprocess.TimeoutExpired("git", kwargs.get("timeout"))
        self.with_deadline(0.3)
        with mock.patch.object(bash_rules.subprocess, "run", side_effect=slow):
            result = bash_rules.check("git commit -m x", self.cfg(), self.cwd, [])
        self.assertEqual(result[0], "ask")
        self.assertIn("ran out of time", result[1])

    def test_time_left_decides_as_before(self):
        self.with_deadline(60)
        self.assertIsNone(bash_rules.check("ls -la", self.cfg(), self.cwd, []))
        self.assertEqual(bash_rules.check("cat .env", self.cfg(), self.cwd, [])[0], "block")
        self.assertEqual(bash_rules.check("git push", self.cfg(), self.cwd, [])[0], "ask")


class CaseFoldTests(TempProject):
    """On a case-insensitive file system `.ENV` is `.env`: Read, Edit and the Bash credential
    pass treat it so, like the Bash config-write matcher (shell_check.ConfigMatcher)."""

    def setUp(self):
        super().setUp()
        if not case_insensitive(self.cwd):
            self.skipTest("the file system is case-sensitive")

    def decide(self, mode, tool_input):
        return guard(mode, {"tool_input": tool_input, "cwd": self.cwd}, env=self.env)[0]

    def test_read_of_a_credential_in_another_case_blocks(self):
        for path in (".ENV", ".Env.Local", "keys/AuthKey.P8", "config/Service-Account.JSON",
                     os.path.join(self.cwd, "ID_RSA")):
            with self.subTest(path=path):
                self.assertEqual(self.decide("read", {"file_path": path}), "block")

    def test_edit_of_a_protected_config_in_another_case_asks(self):
        for path in (".claude/SETTINGS.json", ".Claude/Settings.Local.JSON",
                     ".claude/HARNESS.JSON", "app/.SwiftLint.yml"):
            with self.subTest(path=path):
                self.assertEqual(self.decide("edit", {"file_path": path, "old_string": "a",
                                                      "new_string": "b"}), "ask")

    def test_bash_credential_read_in_another_case_blocks(self):
        for cmd in ("cat .ENV", "cp ID_RSA /tmp/x", "grep KEY .Env.Production"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("bash", {"command": cmd}), "block")

    def test_configured_globs_fold_too(self):
        self.write(".claude/harness.json", json.dumps({"protectedPaths": ["secrets/**"]}))
        self.assertEqual(self.decide("read", {"file_path": "SECRETS/token.txt"}), "block")

    def test_unrelated_paths_still_pass(self):
        self.assertEqual(self.decide("read", {"file_path": "README.md"}), "allow")
        self.assertEqual(self.decide("read", {"file_path": ".env.example"}), "allow")
        self.assertEqual(self.decide("edit", {"file_path": "src/app.py", "old_string": "a",
                                              "new_string": "b"}), "allow")


class FoldFlagTests(unittest.TestCase):
    """matches() folds exactly when shell_check.CASE_INSENSITIVE says so, and folding only adds
    hits (the .example exemption stays case-sensitive)."""

    def test_flag_decides(self):
        globs = bash_rules.DEFAULT_PROTECTED_PATHS
        with mock.patch.object(shell_check, "CASE_INSENSITIVE", True):
            self.assertTrue(bash_rules.matches(".ENV", globs, "/x"))
            self.assertTrue(bash_rules.matches("a/B/.Env.Local", globs, "/x"))
            self.assertTrue(bash_rules.matches(".ENV.EXAMPLE", globs, "/x"))  # exemption: exact
            self.assertFalse(bash_rules.matches(".env.example", globs, "/x"))
            self.assertFalse(bash_rules.matches("README.md", globs, "/x"))
        with mock.patch.object(shell_check, "CASE_INSENSITIVE", False):
            self.assertFalse(bash_rules.matches(".ENV", globs, "/x"))
            self.assertTrue(bash_rules.matches(".env", globs, "/x"))

    def test_folding_agrees_with_the_config_write_matcher(self):
        configs = shell_check.DEFAULT_PROTECTED_CONFIGS
        paths = [".claude/settings.json", ".claude/SETTINGS.json", ".Claude/Settings.Local.JSON",
                 "app/.SwiftLint.yml", "src/app.py"]
        for flag in (True, False):
            with mock.patch.object(shell_check, "CASE_INSENSITIVE", flag):
                matcher = shell_check.ConfigMatcher(configs, "/x", [])
                for path in paths:
                    with self.subTest(flag=flag, path=path):
                        self.assertEqual(bool(matcher.hit(path)),
                                         bash_rules.matches(path, configs, "/x"))


if __name__ == "__main__":
    unittest.main()
