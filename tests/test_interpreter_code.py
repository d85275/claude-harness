"""CH-45: interpreter code the guard did not read is now read like `python3 -c` and `node -e`:

- php, lua and awk programs (`php -r`, `lua -e`, `awk '...'`, gawk `-e` / `--source`);
- a heredoc whose interpreter name is quoted (`"python3" - <<'EOF'`);
- a code option after an option that takes a value (`python3 -W ignore -c`, `node -r x -e`), or
  after a flag the option loop took for a code option (`python3 -E -c`).

A protected-config write or a push in each form asks; plain uses pass. A bare `*` in an awk
program gets the CH-41 python/node rule (also no `|` in the program); in php and lua it stays a
glob. Also from the CH-44 review: a non-string `cwd` and a non-list `edits` ask as bad input,
`edits` no longer hides a Write's `content`, and macOS skips the case probe.
End to end through guard.py, in a temporary project.
Run: python3 -m unittest tests.test_interpreter_code"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # shared helpers
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks",
                                "scripts"))
import bash_rules  # noqa: E402
import guard as g  # noqa: E402
from test_glob_writes import decide, touch  # noqa: E402
from test_guard import GuardTestCase  # noqa: E402
from test_unchecked_cases import TempProject, reason_of, run_guard  # noqa: E402

RM = 'system("rm .flake8")'  # awk: a shell command that deletes a protected config
PUSH = '"git", "push"'  # a push spelled as separate arguments (no `git push` in the text)

# Each form, with a protected-config write in its code. All of them passed on the base.
CONFIG_WRITES = [
    "php -r 'unlink(\".eslintrc.json\");'", "php -r'unlink(\".flake8\");'",
    "php -B 'unlink(\".flake8\");' -R 'echo 1;'", "php8.2 -r 'unlink(\".flake8\");'",
    "php -c /etc/php.ini -r 'unlink(\".flake8\");'",
    "php -d display_errors=1 -r 'unlink(\".flake8\");'",
    "lua -e 'os.remove(\".flake8\")'", "luajit -e 'os.remove(\".flake8\")'",
    "lua5.4 -l socket -e 'os.remove(\".flake8\")'",
    f"awk 'BEGIN{{{RM}}}'", f"gawk 'BEGIN{{{RM}}}' notes.txt", f"mawk 'BEGIN{{{RM}}}'",
    f"awk -F: 'BEGIN{{{RM}}}'", f"awk -F : -v x=1 'BEGIN{{{RM}}}'",
    f"awk -vx=1 -- 'BEGIN{{{RM}}}'", f"awk -W posix 'BEGIN{{{RM}}}'",
    f"gawk -e 'BEGIN{{{RM}}}' notes.txt", f"gawk -f lib.awk -e 'BEGIN{{{RM}}}'",
    f"gawk --source='BEGIN{{{RM}}}'", f"gawk --source 'BEGIN{{{RM}}}'",
    f"gawk --sou 'BEGIN{{{RM}}}'", f"gawk -nve 'BEGIN{{{RM}}}'",
    # a cluster whose later letter could be -f or -e: the operand is still read as the program
    f"gawk -Lfatal 'BEGIN{{{RM}}}'", f"gawk -ofoo 'BEGIN{{{RM}}}'", f"awk -safe 'BEGIN{{{RM}}}'",
    # an option value is read as code too (gawk reads `-dv` as -d with the value v)
    f"gawk -dv 'BEGIN{{{RM}}}' notes.txt", "awk -v f=.flake8 'BEGIN{print 1 > f}'",
    f"ls | awk '{{{RM}}}'", f"/usr/bin/awk 'BEGIN{{{RM}}}'",
    "\"python3\" - <<'EOF'\nopen('.flake8', 'w').write('')\nEOF",
    "'node' <<'EOF'\nrequire('fs').unlinkSync('.eslintrc.json')\nEOF",
    "py\\thon3 - <<'EOF'\nopen('.flake8', 'w')\nEOF",
    "\"awk\" -f /dev/stdin <<'EOF'\nBEGIN { " + RM + " }\nEOF",
    "python3 -W ignore -c 'open(\".flake8\", \"w\")'",
    "python3 -X dev -c 'open(\".flake8\", \"w\")'",
    "python3 -E -c 'open(\".flake8\", \"w\")'",
    "node -r ./x.js -e 'require(\"fs\").unlinkSync(\".eslintrc.json\")'",
    "node --require ./x.js -e 'require(\"fs\").unlinkSync(\".eslintrc.json\")'",
    "node --import ./x.mjs -p 'require(\"fs\").unlinkSync(\".eslintrc.json\")'",
    "ruby -I lib -e 'File.delete(\".flake8\")'", "ruby -r json -e 'File.delete(\".flake8\")'",
    "ruby -p -e 'File.delete(\".flake8\")'", "perl -I lib -e 'unlink \".flake8\"'",
    # review round 1: a value option at the end of a cluster, code glued in a cluster, long forms
    "python3 -IW ignore -c 'open(\".flake8\", \"w\")'",
    "python3 -bX dev -c 'open(\".flake8\", \"w\")'",
    "ruby -wr json -e 'File.delete(\".flake8\")'", "php -nd x=1 -r 'unlink(\".flake8\");'",
    "python3 -Ic'open(\".flake8\", \"w\")'", "python3 -c'\nopen(\".flake8\", \"w\")'",
    "node --eval='require(\"fs\").unlinkSync(\".eslintrc.json\")'",
    "node --print='require(\"fs\").unlinkSync(\".eslintrc.json\")'",
    "php --run 'unlink(\".flake8\");'", "php --run='unlink(\".flake8\");'",
    "php --process-code 'unlink(\".flake8\");'",
    # glued awk program options: macOS awk ignores them and runs the operand
    f"awk -ex 'BEGIN{{{RM}}}'", f"awk --source=x 'BEGIN{{{RM}}}'",
    f"awk -Ex.awk 'BEGIN{{{RM}}}'", f"awk --exec=x 'BEGIN{{{RM}}}'",
    f"awk -fx.awk 'BEGIN{{{RM}}}'",
    # review round 2: a next-word value that starts with - gives no program either
    f"awk -e -- 'BEGIN{{{RM}}}'", f"awk -e -x 'BEGIN{{{RM}}}'",
    f"awk -e -v x=1 'BEGIN{{{RM}}}'", f"awk -E -- 'BEGIN{{{RM}}}'",
    f"awk --source -- 'BEGIN{{{RM}}}'", f"awk --exec -- 'BEGIN{{{RM}}}'"]

# Review round 1 (Critical): a code word `-` or `-m` read as an option ended the loop, so a
# later code option went unread. These asked on the base, and must still ask.
LOOP_END_WRITES = [
    "perl -e - -e 'unlink \".flake8\"'", "perl -E - -E 'unlink \".flake8\"'",
    "ruby -e - -e 'File.delete(\".flake8\")'", "python3 -c -m -c 'open(\".flake8\",\"w\")'",
    "node -e - -e 'require(\"fs\").unlinkSync(\".eslintrc.json\")'"]
LOOP_END_PUSHES = ["perl -e - -e 'system(\"git\",\"push\")'",
                   "ruby -e - -e 'system(\"git\",\"push\")'"]

# Each form, with a push spelled as separate arguments. All of them passed on the base.
PUSHES = [
    f"php -r 'proc_open([{PUSH}], [], $p);'",
    f"lua -e 'os.execute(table.concat({{{PUSH}}}, \" \"))'",
    f"awk 'BEGIN{{printf \"%s %s\\n\", {PUSH} | \"sh\"}}'",
    f"gawk -e 'BEGIN{{printf \"%s %s\\n\", {PUSH} | \"sh\"}}'",
    f"awk -e -- 'BEGIN{{printf \"%s %s\\n\", {PUSH} | \"sh\"}}'",
    f"\"python3\" - <<'EOF'\nimport subprocess\nsubprocess.run([{PUSH}])\nEOF",
    f"python3 -W ignore -c 'import subprocess; subprocess.run([{PUSH}])'",
    f"node -r ./x.js -e 'require(\"child_process\").execSync([{PUSH}].join(\" \"))'"]

# Plain uses: they passed on the base and still pass, with a protected config in the folder.
PLAIN = [
    "awk '{print $1}' notes.txt", "awk -F: '{print $1}' /etc/passwd", "awk 'NR==1' notes.txt",
    "ps aux | awk '{print $2}'", "git log --oneline | awk '{print $1}' | head -3",
    "awk -F, -v OFS=, '{print $1, $2}' a.csv", "awk 'END {print NR}' notes.txt",
    "awk '/TODO/ {n++} END {print n}' notes.txt", "awk '{print $1 * 2}' notes.txt",
    "awk '{s += $1 * 2} END {print s}' notes.txt", "awk 'BEGIN {print 2 * 3}'",
    "awk -f report.awk lint.xml", "awk '{print}' lint.xml", "gawk -e '{print}' lint.xml",
    "php -r 'echo 1;'", "php -r 'echo PHP_VERSION, \"\\n\";'", "php -v",
    "lua -e 'print(1)'", "lua -e 'print(_VERSION)'", "luajit -v",
    "python3 -W ignore -c 'print(2 * 3)'", "node -r ./x.js -e 'console.log(2 * 3)'",
    "python3 -E -c 'print(1)'", "awk '$1 > 0 || $2 * 2' notes.txt",
    "gawk -e 'BEGIN{x = 2 * 3}' -e '{print x}' notes.txt"]

# A bare `*` that is a glob: an awk program with `|` or a shell call, awk not alone in the
# command, and php or lua code (the CH-41 rule stays python/node; awk is added).
STARS = [
    "awk 'BEGIN{print \"rm -f *\" | \"sh\"}'", "awk 'BEGIN{system(\"rm -f *\")}'",
    "awk 'BEGIN{while ((\"ls *\" | getline l) > 0) print l}'",
    "ls -l | awk '{print $5 * 2}'", "awk '{print $1 * 2}' notes.txt | sh",
    "awk '{print $1 * 2}' notes.txt && make clean", "xargs awk '{print $1 * 2}'",
    "./awk '{print $1 * 2}' notes.txt", "awk \"{print \\$1 * 2}\" notes.txt",
    "php -r 'echo 2 * 3;'", "lua -e 'print(2 * 3)'",
    # review round 1: the `|` is in another piece of the awk code than the `*`
    "awk -v 'x=*' 'BEGIN{print \"rm -f \" x | \"sh\"}'",
    "awk -v x='*' 'BEGIN{print \"rm -f \" x | \"sh\"}'",
    "gawk -e 'BEGIN{x=\"*\"}' -e 'BEGIN{print \"rm -f \" x | \"sh\"}'",
    "awk -v x='*' 'BEGIN{print \"rm -f \" x |& \"sh\"}'",
    # review round 2: a gawk indirect call names its function at run time
    "gawk 'BEGIN{f = \"sys\" \"tem\"; @f(\"rm -f *\")}'",
    "gawk -v x='*' 'BEGIN{f = \"sys\" \"tem\"; @f(\"rm -f \" x)}'"]


class InterpreterCodeTests(GuardTestCase):
    def expect(self, commands, expected, cwd=None):
        for cmd in commands:
            with self.subTest(cmd=cmd):
                self.assertEqual(decide(cmd, cwd or self.cwd)[0], expected)

    def test_a_config_write_in_each_form_asks(self):
        for cmd in CONFIG_WRITES:
            with self.subTest(cmd=cmd):
                verdict, reason = decide(cmd, self.cwd)
                self.assertEqual(verdict, "ask")
                self.assertIn("protected config", reason)

    def test_a_code_word_that_ends_the_loop_does_not_hide_later_code(self):
        for cmd in LOOP_END_WRITES:
            with self.subTest(cmd=cmd):
                verdict, reason = decide(cmd, self.cwd)
                self.assertEqual(verdict, "ask")
                self.assertIn("protected config", reason)
        self.expect(LOOP_END_PUSHES, "ask")
        self.config(pushPolicy="deny")
        self.expect(LOOP_END_PUSHES, "block")

    def test_a_push_in_each_form_asks(self):
        for cmd in PUSHES:
            with self.subTest(cmd=cmd):
                verdict, reason = decide(cmd, self.cwd)
                self.assertEqual(verdict, "ask")
                self.assertIn("Publishing command", reason)

    def test_a_push_in_each_form_blocks_under_deny(self):
        self.config(pushPolicy="deny")
        self.expect(PUSHES, "block")

    def test_plain_uses_pass(self):
        touch(os.path.join(self.cwd, "lint.xml"), os.path.join(self.cwd, "notes.txt"))
        self.expect(PLAIN, "allow")

    def test_bare_stars_that_may_be_globs_ask(self):
        self.expect(STARS, "ask")  # as `python3 -c` does: with or without a config there
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect(STARS, "ask")

    def test_awk_operands_are_not_code_once_the_program_is_given(self):
        # -f / -E name a program file and -e / --source give the text, each with its value in
        # the next word: the operands are input.
        self.expect(["awk -f x.awk .flake8", "gawk -E x.awk .flake8", "gawk --file x.awk .flake8",
                     "gawk -e '{print}' .flake8", "gawk --source '{print}' .flake8",
                     "awk -F: '{print}' .flake8"], "allow")
        # Without them the first operand is the program, even after -v / -F values, and so it is
        # after a glued one (macOS awk ignores -e, -E, --source and --exec and runs the operand).
        self.expect(["awk -v x=1 'BEGIN{print \".flake8\"}'", "gawk --file=x.awk .flake8",
                     "awk -fx.awk .flake8", "awk -e'{print}' .flake8"], "ask")

    def test_a_redirect_in_an_awk_program_still_asks(self):
        # The raw redirect check read it on the base too.
        self.expect(["awk 'BEGIN{print \"x\" > \".flake8\"}'"], "ask")


class HookInputTests(TempProject):
    """From the CH-44 review: a cwd that is not a string crashed matches() (a crash ask, also
    where a block was due) and a falsy `edits` hid a Write's content from the weakening check."""

    def test_a_cwd_that_is_not_a_string_asks_as_bad_input(self):
        # Base: a crash ask ("hook crashed").
        for mode, tool_input in (("bash", {"command": "ls"}),
                                 ("bash", {"command": "cat .env"}),
                                 ("read", {"file_path": "README.md"}),
                                 ("edit", {"file_path": "a.txt", "old_string": "a",
                                           "new_string": "b"})):
            for cwd in (5, 1.5, True, ["/tmp"], {"a": "b"}):
                with self.subTest(mode=mode, cwd=cwd):
                    got, answer, _, _ = run_guard(mode, {"tool_input": tool_input, "cwd": cwd},
                                                  env=self.env)
                    self.assertEqual(got, "ask")
                    reason = reason_of(answer)
                    self.assertIn("hook input: cwd", reason)
                    self.assertIn("not a string", reason)
                    self.assertNotIn("hook crashed", reason)

    def test_a_bad_cwd_keeps_a_block(self):
        # The rules still run, so a block stays a block (review round 1: asking first turned the
        # base's device-reset block into an ask). A Read of a built-in credential path blocks
        # too (base: a crash ask), since those patterns do not depend on the folder.
        stub = os.path.join(self.tmp, "bin")
        os.makedirs(stub)
        with open(os.path.join(stub, "pgrep"), "w") as f:  # another build is running
            f.write("#!/bin/sh\necho 4242\nexit 0\n")
        os.chmod(os.path.join(stub, "pgrep"), 0o755)
        env = dict(self.env, PATH=stub + os.pathsep + os.environ.get("PATH", ""))
        for cwd in (5, ["/tmp"]):
            with self.subTest(cwd=cwd):
                got, _, err, _ = run_guard("bash", {"tool_input": {
                    "command": "xcrun simctl erase all"}, "cwd": cwd}, env=env)
                self.assertEqual(got, "block", err)
                got, _, err, _ = run_guard("read", {"tool_input": {"file_path": ".env"},
                                                    "cwd": cwd}, env=self.env)
                self.assertEqual(got, "block", err)

    def test_a_missing_or_falsy_cwd_is_still_the_current_folder(self):
        # As on the base: never weaker, so a block that was due stays a block.
        got, _, _, _ = run_guard("bash", {"tool_input": {"command": "ls"}}, env=self.env)
        self.assertEqual(got, "allow")
        for cwd in (None, 0, False, "", [], {}):
            for mode, tool_input in (("read", {"file_path": ".env"}),
                                     ("bash", {"command": "cat .env"})):
                with self.subTest(cwd=cwd, mode=mode):
                    got, _, _, _ = run_guard(mode, {"tool_input": tool_input, "cwd": cwd},
                                             env=self.env)
                    self.assertEqual(got, "block")

    def test_edits_that_is_not_a_list_asks(self):
        for edits in (None, False, 0, "", "x", {}, {"old_string": "a"}):
            with self.subTest(edits=edits):
                got, answer, _, _ = run_guard("edit", {"tool_input": {
                    "file_path": "t.py", "content": "@unittest.skip('x')\n", "edits": edits},
                    "cwd": self.cwd}, env=self.env)
                self.assertEqual(got, "ask")
                self.assertIn("tool_input.edits", reason_of(answer))

    def test_an_empty_edits_list_does_not_hide_the_content(self):
        # Base: `edits: []` was taken as a MultiEdit with nothing in it; the content was not read.
        got, answer, _, _ = run_guard("edit", {"tool_input": {
            "file_path": "t.py", "content": "@unittest.skip('x')\n", "edits": []},
            "cwd": self.cwd}, env=self.env)
        self.assertEqual(got, "ask")
        self.assertIn("adds a test skip", reason_of(answer))
        got, answer, _, _ = run_guard("edit", {"tool_input": {
            "file_path": "t.py", "edits": [{"old_string": "a", "new_string": "b"}],
            "old_string": "x", "new_string": "@unittest.skip('x')"}, "cwd": self.cwd},
            env=self.env)
        self.assertEqual(got, "ask")

    def test_plain_edits_still_pass(self):
        for tool_input in ({"file_path": "t.py", "edits": [{"old_string": "a",
                                                           "new_string": "b"}]},
                           {"file_path": "t.py", "content": "x = 1\n"},
                           {"file_path": "t.py", "old_string": "a", "new_string": "b"}):
            with self.subTest(tool_input=tool_input):
                got, _, _, _ = run_guard("edit", {"tool_input": tool_input, "cwd": self.cwd},
                                         env=self.env)
                self.assertEqual(got, "allow")

    def test_macos_skips_the_case_probe(self):
        for platform, calls in (("darwin", 0), ("linux", 1)):
            with self.subTest(platform=platform):
                with mock.patch.object(bash_rules, "folds_case", return_value=True) as probe:
                    got, _ = self.main("read", {"tool_input": {"file_path": ".ENV"},
                                                "cwd": self.cwd},
                                       [mock.patch.object(g.sys, "platform", platform)])
                self.assertEqual(got, "block")  # folded either way
                self.assertEqual(probe.call_count, calls)


if __name__ == "__main__":
    unittest.main()
