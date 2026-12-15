"""CH-44: the guard's last unchecked cases ask (Bash, Read and Edit; Notification only warns).

- a hook input whose `tool_input` is not an object, or whose `command` / `file_path` is present
  but not a string;
- the Read guard checks the built-in credential paths before it loads the project config;
- a Write over an existing file that is not a regular file (a FIFO, a device, a folder);
- a `git commit` in more than 4 `git -C` folders;
- a `.claude/harness.json` that cannot be used at all (unreadable, not JSON, not an object);
- letter case also folds when a probe finds the project folder's file system ignores it; macOS
  folds as before, so folding is never weaker than the base;
- hooks.json: the hook timeouts, `"onFailure": "block"` on the PreToolUse hooks only (CH-50), and a
  SessionStart check that warns in one line when `python3` is missing or does not work.
Run: python3 -m unittest tests.test_unchecked_cases"""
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
import guard as g  # noqa: E402
import harness_config  # noqa: E402
import shell_check  # noqa: E402

FIELD = {"bash": "command", "read": "file_path", "edit": "file_path"}
HEALTHY = {"bash": {"command": "ls"}, "read": {"file_path": "README.md"},
           "edit": {"file_path": "a.txt", "old_string": "a", "new_string": "b"}}


def base_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    env.update(extra or {})
    return env


def run_guard(mode, payload=None, raw=None, env=None, timeout=30):
    """(decision, stdout JSON or None, stderr, seconds) of the guard run as the hook runs it."""
    text = raw if raw is not None else json.dumps(payload)
    begin = time.monotonic()
    proc = subprocess.run([sys.executable, "-I", GUARD, mode], input=text, capture_output=True,
                          text=True, timeout=timeout, env=base_env(env))
    seconds = time.monotonic() - begin
    if proc.returncode == 2:
        return "block", None, proc.stderr, seconds
    if proc.returncode != 0:
        raise AssertionError(f"unexpected exit {proc.returncode}: {proc.stderr}")
    if not proc.stdout.strip():
        return "allow", None, proc.stderr, seconds
    answer = json.loads(proc.stdout)  # exactly one JSON object
    return (answer.get("hookSpecificOutput", {}).get("permissionDecision", "allow"), answer,
            proc.stderr, seconds)


def reason_of(answer):
    return answer["hookSpecificOutput"]["permissionDecisionReason"]


def case_insensitive(folder):
    """Probe the file system the way the tests always have: create a file, look for its
    upper-case name."""
    probe = os.path.join(folder, "case-probe-ch44")
    open(probe, "w").close()
    try:
        return os.path.exists(os.path.join(folder, "CASE-PROBE-CH44"))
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

    def config_path(self):
        return os.path.join(self.cwd, ".claude", "harness.json")

    def write_config(self, text):
        with open(self.config_path(), "w") as f:
            f.write(text)

    def main(self, mode, payload, patches=()):
        """guard.main as the hook runs it, in this process. Returns (decision, stdout JSON)."""
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(mock.patch.object(g.sys, "argv", ["guard.py", mode]))
            stack.enter_context(mock.patch.object(g.sys, "stdin",
                                                  io.StringIO(json.dumps(payload))))
            stack.enter_context(mock.patch.object(g, "ANSWERED", False))
            stack.enter_context(mock.patch.object(g, "MODE", ""))
            stack.enter_context(mock.patch.object(g, "CONFIG_WARNING", ""))
            stack.enter_context(mock.patch.object(g.tempfile, "tempdir", self.markers))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            with self.assertRaises(SystemExit) as cm:
                g.main(start=time.monotonic())
        if cm.exception.code == 2:
            return "block", None
        self.assertEqual(cm.exception.code, 0)
        text = out.getvalue().strip()
        if not text:
            return "allow", None
        answer = json.loads(text)
        return answer.get("hookSpecificOutput", {}).get("permissionDecision", "allow"), answer


class ToolInputShapeTests(TempProject):
    """Base: a falsy tool_input, or a null/0/empty command or file_path, was checked as an empty
    call and allowed; other odd shapes crashed (ask, "hook crashed"). Now: ask, naming the field."""

    def test_tool_input_that_is_not_an_object_asks(self):
        for mode in ("bash", "read", "edit"):
            for tool_input in (None, [], [1], "", "ls", 0, 5, False, True):
                with self.subTest(mode=mode, tool_input=tool_input):
                    got, answer, _, _ = run_guard(mode, {"tool_input": tool_input,
                                                         "cwd": self.cwd}, env=self.env)
                    self.assertEqual(got, "ask")
                    reason = reason_of(answer)
                    self.assertIn("hook input", reason)
                    self.assertIn("tool_input", reason)
                    self.assertIn("not checked", reason)

    def test_missing_tool_input_asks(self):
        for mode in ("bash", "read", "edit"):
            with self.subTest(mode=mode):
                got, answer, _, _ = run_guard(mode, {"cwd": self.cwd}, env=self.env)
                self.assertEqual(got, "ask")
                self.assertIn("tool_input", reason_of(answer))

    def test_field_present_but_not_a_string_asks(self):
        for mode in ("bash", "read", "edit"):
            field = FIELD[mode]
            for value in (None, 0, 5, 1.5, False, [], ["ls"], {}, {"a": "b"}):
                with self.subTest(mode=mode, value=value):
                    tool_input = dict(HEALTHY[mode])
                    tool_input[field] = value
                    got, answer, _, _ = run_guard(mode, {"tool_input": tool_input,
                                                         "cwd": self.cwd}, env=self.env)
                    self.assertEqual(got, "ask")
                    reason = reason_of(answer)
                    self.assertIn(f"tool_input.{field}", reason)
                    self.assertIn("not a string", reason)
                    self.assertIn("not checked", reason)

    def test_healthy_input_decides_as_before(self):
        for mode in ("bash", "read", "edit"):
            with self.subTest(mode=mode):
                got, _, _, _ = run_guard(mode, {"tool_input": HEALTHY[mode], "cwd": self.cwd},
                                         env=self.env)
                self.assertEqual(got, "allow")
        got = run_guard("read", {"tool_input": {"file_path": ".env"}, "cwd": self.cwd},
                        env=self.env)[0]
        self.assertEqual(got, "block")

    def test_notification_input_is_not_checked_for_tool_input(self):
        got, answer, _, _ = run_guard("notify", {"message": "x", "cwd": self.cwd,
                                                 "tool_input": 5}, env=self.env)
        self.assertEqual(got, "allow")
        self.assertIsNone(answer)


class ReadBuiltinFirstTests(TempProject):
    """The Read guard checks the built-in credential paths before it loads the project config, so
    a config that is slow, hangs or fails to load cannot turn that block into an ask."""

    def test_builtin_paths_block_before_the_config_loads(self):
        # Base: load_config ran first; its failure was a crash, which asks.
        boom = mock.patch.object(g, "load_config", side_effect=AssertionError("config first"))
        for path in (".env", "keys/AuthKey_AB.p8", os.path.join(self.cwd, "id_ed25519")):
            with self.subTest(path=path):
                got, _ = self.main("read", {"tool_input": {"file_path": path}, "cwd": self.cwd},
                                   [boom])
                self.assertEqual(got, "block")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs mkfifo")
    def test_a_hanging_config_does_not_turn_the_block_into_an_ask(self):
        # Base: the FIFO in place of harness.json hung the config load; the watchdog asked at 7.5 s.
        os.mkfifo(self.config_path())
        got, _, err, seconds = run_guard("read", {"tool_input": {"file_path": ".env"},
                                                  "cwd": self.cwd}, env=self.env)
        self.assertEqual(got, "block")
        self.assertIn("protected credential", err)
        self.assertLess(seconds, 5)

    def test_project_paths_still_block_after_the_config_loads(self):
        self.write_config(json.dumps({"protectedPaths": ["secret/**"]}))
        got = run_guard("read", {"tool_input": {"file_path": "secret/a.txt"}, "cwd": self.cwd},
                        env=self.env)[0]
        self.assertEqual(got, "block")
        got = run_guard("read", {"tool_input": {"file_path": "README.md"}, "cwd": self.cwd},
                        env=self.env)[0]
        self.assertEqual(got, "allow")


class NonRegularWriteTests(TempProject):
    """A Write replaces a file, and the weakening check reads the old one. Only a regular file is
    read: anything else (a FIFO, a device, a folder) asks without reading it."""

    def write_call(self, path, content="x\n"):
        return run_guard("edit", {"tool_input": {"file_path": path, "content": content},
                                  "cwd": self.cwd}, env=self.env)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs mkfifo")
    def test_write_over_a_fifo_asks_at_once(self):
        # Base: the read never returned; the watchdog asked at about 7.5 s.
        fifo = os.path.join(self.cwd, "notes.txt")
        os.mkfifo(fifo)
        got, answer, _, seconds = self.write_call(fifo)
        self.assertEqual(got, "ask")
        self.assertIn("not a regular file", reason_of(answer))
        self.assertIn("FIFO", reason_of(answer))
        self.assertLess(seconds, 5)

    @unittest.skipUnless(os.path.exists("/dev/null"), "needs /dev/null")
    def test_write_over_a_device_asks(self):
        # Base: /dev/null read as empty, so the Write passed.
        for path in ("/dev/null", os.path.join(self.cwd, "devlink")):
            if path != "/dev/null":
                os.symlink("/dev/null", path)
            with self.subTest(path=path):
                got, answer, _, _ = self.write_call(path)
                self.assertEqual(got, "ask")
                self.assertIn("not a regular file", reason_of(answer))
                self.assertIn("device", reason_of(answer))

    def test_write_over_a_folder_asks(self):
        os.makedirs(os.path.join(self.cwd, "out"))
        got, answer, _, _ = self.write_call("out")
        self.assertEqual(got, "ask")
        self.assertIn("not a regular file", reason_of(answer))

    @unittest.skipUnless(os.path.exists("/dev/zero"), "needs /dev/zero")
    def test_an_endless_device_is_not_read(self):
        # /dev/zero has size 0 and never ends. The read is made to fail here, so the base (which
        # read it and took a failed read as an empty file) allows instead of hanging.
        def no_read(*args, **kwargs):
            raise AssertionError("read a file that is not a regular file")
        patches = [mock.patch.object(g, "open", side_effect=no_read, create=True),
                   mock.patch.object(g.os, "fdopen", side_effect=no_read)]
        got, answer = self.main("edit", {"tool_input": {"file_path": "/dev/zero",
                                                        "content": "x"}, "cwd": self.cwd},
                                patches)
        self.assertEqual(got, "ask")
        self.assertIn("not a regular file", reason_of(answer))

    def test_regular_files_are_still_checked(self):
        path = os.path.join(self.cwd, "t.py")
        with open(path, "w") as f:
            f.write("x = 1\n")
        self.assertEqual(self.write_call(path)[0], "allow")
        got, answer, _, _ = self.write_call(path, "@unittest.skip('x')\n")
        self.assertEqual(got, "ask")
        self.assertIn("adds a test skip", reason_of(answer))
        os.symlink(path, os.path.join(self.cwd, "link.py"))  # a link to a regular file
        self.assertEqual(self.write_call("link.py")[0], "allow")
        self.assertEqual(self.write_call("new.py")[0], "allow")  # a new file

    def test_a_skip_already_in_the_old_file_is_not_added(self):
        path = os.path.join(self.cwd, "t.py")
        with open(path, "w") as f:
            f.write("@unittest.skip('x')\n")
        self.assertEqual(self.write_call(path, "@unittest.skip('x')\ny = 2\n")[0], "allow")


class CommitFolderLimitTests(TempProject):
    """Base: a commit in more than 4 `git -C` folders checked the first 4 and allowed the rest
    with a notice ("folders not checked"). Now it asks."""

    def check(self, count):
        for i in range(count):
            os.makedirs(os.path.join(self.cwd, f"d{i}"), exist_ok=True)
        cmd = "; ".join(f"git -C d{i} commit -m x" for i in range(count))
        with mock.patch.object(bash_rules, "staged_generated") as staged:
            result = bash_rules.check(cmd, dict(harness_config.DEFAULTS), self.cwd, [])
        return result, staged.call_count

    def test_more_than_four_folders_ask(self):
        for count in (5, 6, 9):
            with self.subTest(count=count):
                result, _ = self.check(count)
                self.assertEqual(result[0], "ask")
                self.assertIn(f"{count} folders", result[1])
                self.assertIn("more than 4", result[1])

    def test_four_folders_are_checked_as_before(self):
        result, calls = self.check(4)
        self.assertIsNone(result)
        self.assertEqual(calls, 4)

    def test_hits_in_the_first_folders_still_ask(self):
        def hit(folder, board, roots, deadline, found):
            found.append("dist/app.js")
        for i in range(5):
            os.makedirs(os.path.join(self.cwd, f"d{i}"))
        cmd = "; ".join(f"git -C d{i} commit -m x" for i in range(5))
        with mock.patch.object(bash_rules, "staged_generated", side_effect=hit):
            result = bash_rules.check(cmd, dict(harness_config.DEFAULTS), self.cwd, [])
        self.assertEqual(result[0], "ask")


class BrokenConfigTests(TempProject):
    """A harness.json that cannot be used at all drops every rule in it. Base: a warning once per
    session, and the calls passed. Now Bash, Read and Edit ask, naming the file and the error,
    until it is fixed; Notification keeps the warning. A block stays a block."""

    def call(self, mode="bash", tool_input=None, session="s1"):
        payload = {"tool_input": tool_input or HEALTHY[mode], "cwd": self.cwd,
                   "session_id": session}
        return run_guard(mode, payload, env=self.env)

    def test_each_guarded_mode_asks_and_names_the_file_and_the_error(self):
        for text, error in (("{not json", "JSONDecodeError"), ("[1, 2]", "JSON object"),
                            ('"text"', "JSON object"), ("", "JSONDecodeError")):
            self.write_config(text)
            for mode in ("bash", "read", "edit"):
                with self.subTest(text=text, mode=mode):
                    got, answer, _, _ = self.call(mode, session=f"{mode}-{text}")
                    self.assertEqual(got, "ask")
                    reason = reason_of(answer)
                    self.assertIn(self.config_path(), reason)
                    self.assertIn(error, reason)
                    self.assertIn("until", reason)

    def test_bad_utf8_asks(self):
        with open(self.config_path(), "wb") as f:
            f.write(b'{"pushPolicy": "\xff"}')
        got, answer, _, _ = self.call()
        self.assertEqual(got, "ask")
        self.assertIn("UnicodeDecodeError", reason_of(answer))

    def test_a_folder_in_place_of_the_file_asks(self):
        os.makedirs(self.config_path())
        got, answer, _, _ = self.call()
        self.assertEqual(got, "ask")
        self.assertIn(self.config_path(), reason_of(answer))

    def test_it_keeps_asking_until_it_is_fixed(self):
        self.write_config("{not json")
        for _ in range(3):  # the same session: the warning is shown once, the ask stays
            got, answer, _, _ = self.call()
            self.assertEqual(got, "ask")
            self.assertIn(self.config_path(), reason_of(answer))
        self.write_config(json.dumps({"pushPolicy": "ask"}))
        got, answer, _, _ = self.call()
        self.assertEqual((got, answer), ("allow", None))

    def test_another_rule_that_asks_still_names_the_broken_file(self):
        self.write_config("{not json")
        self.call()  # the warning is delivered once in this session
        got, answer, _, _ = self.call(tool_input={"command": "git push origin HEAD"})
        self.assertEqual(got, "ask")
        reason = reason_of(answer)
        self.assertIn("Publishing command", reason)
        self.assertIn(self.config_path(), reason)

    def test_a_block_stays_a_block(self):
        self.write_config("{not json")
        self.assertEqual(self.call("read", {"file_path": ".env"})[0], "block")
        self.assertEqual(self.call("bash", {"command": "cat .env"})[0], "block")

    def test_notification_only_warns(self):
        self.write_config("{not json")
        got, answer, _, _ = run_guard("notify", {"message": "x", "cwd": self.cwd},
                                      env=dict(self.env, PATH=""))
        self.assertEqual(got, "allow")
        self.assertIn("harness.json problems", answer["systemMessage"])
        self.assertNotIn("hookSpecificOutput", answer)

    def test_other_config_problems_keep_the_warning_only(self):
        self.write_config(json.dumps({"pushPolicy": "ask", "bogus": 1}))
        got, answer, _, _ = self.call()
        self.assertEqual(got, "allow")
        self.assertIn("bogus", answer["systemMessage"])

    def test_one_broken_file_among_several_asks(self):
        self.write_config(json.dumps({"protectedPaths": ["rootsecret/**"]}))
        pkg = os.path.join(self.cwd, "pkg")
        os.makedirs(os.path.join(pkg, ".claude"))
        with open(os.path.join(pkg, ".claude", "harness.json"), "w") as f:
            f.write("{bad")
        payload = {"tool_input": {"command": "ls"}, "cwd": pkg}
        got, answer, _, _ = run_guard("bash", payload,
                                      env=dict(self.env, CLAUDE_PROJECT_DIR=self.cwd))
        self.assertEqual(got, "ask")
        self.assertIn(os.path.join(pkg, ".claude", "harness.json"), reason_of(answer))

    def test_the_loader_reports_which_files_are_unusable(self):
        self.write_config("{not json")
        cfg, errors, roots, broken = harness_config.load_for_guard(self.cwd)
        self.assertEqual(cfg, harness_config.DEFAULTS)
        self.assertEqual(len(broken), 1)
        self.assertIn(self.config_path(), broken[0])
        self.assertEqual(harness_config.load_all(self.cwd)[1], errors)  # load_all is unchanged
        self.write_config(json.dumps({"bogus": 1}))
        self.assertEqual(harness_config.load_for_guard(self.cwd)[3], [])

    def test_an_unexpected_loader_failure_is_unusable_too(self):
        self.write_config(json.dumps({"pushPolicy": "ask"}))
        with mock.patch.object(harness_config, "_merge", side_effect=RuntimeError("boom")):
            cfg, errors, _, broken = harness_config.load_for_guard(self.cwd)
        self.assertEqual(cfg, harness_config.DEFAULTS)
        self.assertEqual(len(broken), 1)
        self.assertIn("RuntimeError", broken[0])
        with mock.patch.object(harness_config, "_merge", side_effect=RuntimeError("boom")):
            got, answer = self.main("bash", {"tool_input": {"command": "ls"}, "cwd": self.cwd})
        self.assertEqual(got, "ask")
        self.assertIn("RuntimeError", reason_of(answer))


class CaseProbeTests(TempProject):
    """Letter case folds when the probe (once per call) finds the project folder's file system
    ignores it, or on macOS as before: the probe only adds folding."""

    def test_the_probe_agrees_with_a_created_file(self):
        self.assertEqual(bash_rules.folds_case(self.cwd), case_insensitive(self.cwd))

    def test_probe_answers(self):
        real_lstat = os.lstat
        folder = os.path.join(self.tmp, "probe")
        os.makedirs(os.path.join(folder, "Src"))  # its only entry

        def sensitive(path):
            if os.path.basename(path) == "sRC":
                raise FileNotFoundError(path)
            return real_lstat(path)

        def other_file(path):
            if os.path.basename(path) == "sRC":
                return real_lstat(self.cwd)  # another inode
            return real_lstat(path)

        def same_file(path):
            if os.path.basename(path) == "sRC":
                return real_lstat(os.path.join(folder, "Src"))
            return real_lstat(path)

        def broken(path):
            raise PermissionError(path)
        with mock.patch.object(bash_rules.os, "lstat", side_effect=sensitive):
            self.assertIs(bash_rules.folds_case(folder), False)
        with mock.patch.object(bash_rules.os, "lstat", side_effect=other_file):
            self.assertIs(bash_rules.folds_case(folder), False)
        with mock.patch.object(bash_rules.os, "lstat", side_effect=same_file):
            self.assertIs(bash_rules.folds_case(folder), True)
        with mock.patch.object(bash_rules.os, "lstat", side_effect=broken):
            self.assertIsNone(bash_rules.folds_case(folder))
        self.assertIsNone(bash_rules.folds_case(os.path.join(self.tmp, "missing")))
        self.assertIsNone(bash_rules.folds_case(5))

    def test_a_folder_with_no_lettered_entries_probes_its_own_name(self):
        folder = os.path.join(self.tmp, "Empty")
        os.makedirs(folder)
        self.assertEqual(bash_rules.folds_case(folder), case_insensitive(folder))
        bare = os.path.join(self.tmp, "123")
        os.makedirs(os.path.join(bare, "456"))
        self.assertIsNone(bash_rules.folds_case(bare))  # nothing to swap: cannot tell

    def read(self, path, patches=()):
        return self.main("read", {"tool_input": {"file_path": path}, "cwd": self.cwd},
                         list(patches))[0]

    def test_a_case_insensitive_project_folds_on_any_platform(self):
        # Base: folding followed sys.platform only, so on Linux (no folding) a Read of .ENV on a
        # case-insensitive file system passed. The real probe runs here.
        if not case_insensitive(self.cwd):
            self.skipTest("the file system is case-sensitive")
        before = shell_check.CASE_INSENSITIVE
        with mock.patch.object(shell_check, "CASE_INSENSITIVE", False):  # the Linux default
            self.assertEqual(self.read(".ENV", [mock.patch.object(g.sys, "platform", "linux")]),
                             "block")
            self.assertIs(shell_check.CASE_INSENSITIVE, False)  # restored after the call
        self.assertEqual(shell_check.CASE_INSENSITIVE, before)

    def test_folding_is_never_weaker_than_the_platform_rule(self):
        # Fold when the probe says the file system ignores case, or on macOS (the base rule):
        # a case-sensitive project volume on macOS still folds, the probe only adds folding.
        for found in (True, False, None):
            for platform in ("darwin", "linux"):
                expected = "block" if found is True or platform == "darwin" else "allow"
                with self.subTest(probe=found, platform=platform):
                    patches = [mock.patch.object(bash_rules, "folds_case", return_value=found),
                               mock.patch.object(g.sys, "platform", platform)]
                    with mock.patch.object(shell_check, "CASE_INSENSITIVE",
                                           platform == "darwin"):  # the module default there
                        self.assertEqual(self.read(".ENV", patches), expected)
                        self.assertEqual(self.read(".env", patches), "block")

    def test_a_case_sensitive_project_on_macos_still_folds_other_paths(self):
        # A path on another, case-insensitive volume, read from a case-sensitive project folder.
        patches = [mock.patch.object(bash_rules, "folds_case", return_value=False),
                   mock.patch.object(g.sys, "platform", "darwin")]
        for mode, tool_input in (("bash", {"command": "cat /Users/me/.ENV"}),
                                 ("read", {"file_path": "/Users/me/.ENV"})):
            with self.subTest(mode=mode):
                got, _ = self.main(mode, {"tool_input": tool_input, "cwd": self.cwd}, patches)
                self.assertEqual(got, "block")
        got, answer = self.main("edit", {"tool_input": {"file_path": ".claude/SETTINGS.json",
                                                        "old_string": "a", "new_string": "b"},
                                         "cwd": self.cwd}, patches)
        self.assertEqual(got, "ask")

    def test_the_probe_runs_once_per_call(self):
        # Off macOS: there the probe is skipped (CH-45, test_interpreter_code).
        with mock.patch.object(bash_rules, "folds_case", return_value=True) as probe, \
                mock.patch.object(g.sys, "platform", "linux"):
            self.main("bash", {"tool_input": {"command": "cat a b c d e .ENV"}, "cwd": self.cwd})
        self.assertEqual(probe.call_count, 1)
        probe.assert_called_with(self.cwd)


class HooksJsonTests(unittest.TestCase):
    def setUp(self):
        with open(HOOKS_JSON) as f:
            self.hooks = json.load(f)["hooks"]

    def handlers(self, event):
        return [h for entry in self.hooks[event] for h in entry["hooks"]]

    def test_guard_hooks_and_timeouts(self):
        matchers = [e["matcher"] for e in self.hooks["PreToolUse"]]
        self.assertEqual(matchers, ["Bash", "Read", "Grep",  # CH-53
                                    "Edit|Write|MultiEdit|NotebookEdit"])  # CH-56
        for event in ("PreToolUse", "Notification"):
            for hook in self.handlers(event):
                with self.subTest(event=event, command=hook["command"]):
                    self.assertEqual(hook["type"], "command")
                    self.assertEqual(hook["timeout"], 10)
                    self.assertTrue(hook["command"].startswith("python3 -I "))
        self.assertEqual(set(self.hooks), {"PreToolUse", "Notification", "SessionStart"})

    def test_guard_hooks_block_on_failure(self):
        # CH-50: each PreToolUse guard hook sets "onFailure": "block" (Claude Code v2.1.295+), so
        # a hook that cannot start (no python3) or overruns its timeout blocks the call instead of
        # letting it through. Claude Code 2.1.75, 2.1.197 and 2.1.294 were tried with the key: each
        # still loaded and ran the hooks (CH-50.md, Evidence). The key sits on the handler only;
        # Notification and SessionStart keep the default. The handler's keys are pinned so that a
        # key which stops it blocking (such as "async") cannot slip in.
        for event in self.hooks:
            for entry in self.hooks[event]:
                self.assertNotIn("onFailure", entry)
                for hook in entry["hooks"]:
                    with self.subTest(event=event, command=hook["command"]):
                        if event == "PreToolUse":
                            self.assertEqual(hook.get("onFailure"), "block")
                            self.assertEqual(set(hook), {"type", "command", "timeout", "onFailure"})
                        else:
                            self.assertNotIn("onFailure", hook)

    def test_session_start_is_one_small_check(self):
        entries = self.hooks["SessionStart"]
        self.assertEqual(len(entries), 1)
        self.assertNotIn("matcher", entries[0])  # every session start, resume, clear, compact
        (hook,) = entries[0]["hooks"]
        self.assertEqual(hook["type"], "command")
        self.assertEqual(hook["timeout"], 10)
        self.assertNotIn("CLAUDE_PLUGIN_ROOT", hook["command"])  # runs nothing of the plugin's


@unittest.skipUnless(os.path.exists("/bin/sh"), "needs /bin/sh")
class SessionStartCheckTests(unittest.TestCase):
    """The SessionStart command, run with /bin/sh as Claude Code runs it, on a PATH with no
    python3, a broken one, and a working one."""

    def setUp(self):
        with open(HOOKS_JSON) as f:
            self.command = json.load(f)["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_check(self, python3=None):
        folder = os.path.join(self.tmp, "bin")
        os.makedirs(folder, exist_ok=True)
        if python3 is not None:
            python3(os.path.join(folder, "python3"))
        return subprocess.run(["/bin/sh", "-c", self.command], capture_output=True, text=True,
                              timeout=20, env={"PATH": folder, "HOME": self.tmp})

    def assert_warns(self, proc):
        self.assertEqual(proc.returncode, 0)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, proc.stdout)
        answer = json.loads(lines[0])
        self.assertIn("python3", answer["systemMessage"])
        self.assertIn("NOT checked", answer["systemMessage"])
        self.assertEqual(answer["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("python3", answer["hookSpecificOutput"]["additionalContext"])
        for text in (answer["systemMessage"], answer["hookSpecificOutput"]["additionalContext"]):
            self.assertIn("blocked (Claude Code 2.1.295 or newer) or NOT checked (older)", text)

    def test_missing_python3_warns_in_one_line(self):
        self.assert_warns(self.run_check())

    def test_a_python3_that_does_not_work_warns(self):
        def failing(path):
            with open(path, "w") as f:
                f.write("#!/bin/sh\necho 'not a real interpreter' >&2\nexit 1\n")
            os.chmod(path, 0o755)
        self.assert_warns(self.run_check(failing))

    def test_a_python3_that_is_not_executable_warns(self):
        def plain(path):
            with open(path, "w") as f:
                f.write("x\n")
        self.assert_warns(self.run_check(plain))

    def test_a_working_python3_is_silent(self):
        if sys.version_info < (3, 9):
            self.skipTest("the guard needs Python 3.9 or newer")
        proc = self.run_check(lambda path: os.symlink(sys.executable, path))
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
