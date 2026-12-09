"""CH-41: a word made only of `*` (a multiplication, `**kw`, `import *`) is not a glob in python
or node code that is the whole command and holds no STAR_REACHES_GLOB word; everywhere else a
bare `*` asks as before, and every other glob in interpreter code and every shell glob still asks.
End to end through guard.py, in a temporary project.
Run: python3 -m unittest tests.test_interpreter_stars"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # shared helpers
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks",
                                "scripts"))
import shell_check  # noqa: E402
from test_glob_writes import decide, touch  # noqa: E402
from test_guard import GuardTestCase  # noqa: E402

HEREDOC = """python3 - <<'EOF'
def f(**kw):
    return kw
a = 3
print(a ** 2)
s = open('notes.md').read()
print(s.index('**New**'))
EOF"""

MARKDOWN = r"""python3 - <<'EOF'
import re
s = open('docs/tickets/tracker.md').read()
s = re.sub(r'\*\*(\w+)\*\*', r'\1', s)
s = s.replace('**', '')
open('docs/tickets/tracker.md', 'w').write(s)
EOF"""

PASSING = ["python3 -c 'print(2 * 3)'", "python3 -c 'from os.path import *'",
           "python3 -c 'print(3 ** 2)'", "node -e 'console.log(2 * 3)'",
           "python3 -c 'def f(*, a=1): return a'", "python3.12 -c 'print(2 * 3)'",
           "node -p '2 * 3'", "python3 -c 'global x; x = 2 * 3'",
           "python3 -c 'print(len(globals()) * 3)'", HEREDOC, MARKDOWN]

# One spelling per STAR_REACHES_GLOB entry, next to a bare `*` (python3 -c '...; print(2 * 3)').
MARKERS = ["os.system", "os.popen", "subprocess", "shell=True", "os.execvp", "execSync",
           "spawnSync", "posix_spawn", "glob.glob", "Path().rglob", "iglob", "globSync",
           "globby", "fast-glob", "fnmatch", "child_process", "rimraf", "del x", "deleteSync",
           "minimatch", "micromatch", "picomatch", "`ls`", "SYSTEM"]

# Review round 1: routes that asked on the base and passed after the first narrowing.
OTHER_INTERPRETERS = [
    "perl -e 'open(P, \"rm -f * |\"); print <P>'",
    "perl -e 'open(my $fh, \"-|\", \"ls *\"); print <$fh>'",
    "perl -e 'unlink < * >'", "perl -e 'unlink <*>'", "perl -e 'print qx{rm -f *}'",
    "ruby -e 'open(\"|rm -f *\")'", "ruby -e 'IO.read(\"|rm -f *\")'",
    "ruby -e 'File.delete(*Dir.[](\"*\"))'", "ruby -e \"File.delete(*Dir['*'])\"",
    "ruby -e 'puts %x(rm -f *)'", "osascript -e 'do shell script \"rm -f *\"'",
    "deno eval 'Deno.removeSync(\"*\")'", "bun -e 'console.log(2 * 3)'",
    "nodejs -e 'console.log(2 * 3)'", "python2 -c 'print(2 * 3)'"]
NOT_ONE_COMMAND = [
    "python3 -c \"print('rm -f *')\" > f; source f",
    "python3 -c \"print('rm -f *')\" > f; . ./f",
    "python3 -c \"print('rm -f *')\" > c; chmod +x c; ./c",
    "python3 -c \"print('rm -f *')\" | source /dev/stdin",
    "python3 -c \"print('rm -f *')\" | while read l; do eval \"$l\"; done",
    "python3 -c \"print('*')\" | while read l; do rm -f $l; done",
    "python3 -c \"print('*')\" | xargs -I{} find . -name {} -delete",
    "python3 -c \"print('rm -f *')\" | parallel",
    "python3 -c \"print('rm -f *')\" | pwsh -c -",
    "python3 -c 'print(2 * 3)' && make clean",
    "python3 -c \"print('rm -f *')\" | sh", "node -e \"console.log('rm -f *')\" | bash",
    "python3 -c \"print('rm -f *')\" > run.sh", "python3 -c 'print(2 * 3)' > out.txt",
    "rm -f $(python3 -c \"print('*')\")", "source <(python3 -c \"print('rm -f *')\")",
    "python3 -c \"print('rm -f *')\" | xargs -I{} sh -c {}",
    "python3 - <<'EOF' | zsh\nprint('rm -f *')\nEOF",
    "python3 - <<'EOF'\nprint(2 * 3)\nEOF\nrm -f build/x",
    "python3 - <<'EOF' <<'EOT'\nprint(2 * 3)\nEOF\nx\nEOT",
    "sh <<'EOF'\npython3 -c \"print('rm -f *')\" | sh\nEOF",
    "bash -c \"python3 -c 'print(2 * 3)'\"", "eval \"python3 -c 'print(2 * 3)'\"",
    "cd sub && python3 -c 'print(2 * 3)'", "python3 -c 'print(2 * 3)' | head",
    "(python3 -c 'print(2 * 3)')", "python3 -c 'print(2 * 3)' &",
    "python3 <<< 'print(2 * 3)'"]
# Review round 2: python/node named in the command but not its command word.
CODE = "'\"import os,sys;[os.remove(f) for f in sys.argv[1:]]\" *'"
TAR = "tar -cf /dev/null --remove-files *"
NOT_THE_COMMAND_WORD = [
    f"watch -n 9999 python3 -c {CODE}", f"ssh localhost python3 -c {CODE}",
    f"parallel python3 -c {CODE} ::: x", f"sudo -s python3 -c {CODE}",
    "sh -s python3 <<'EOF'\nfor f in *; do rm -f \"$f\"; done\nEOF",
    f"bash -s node <<'EOF'\n{TAR}\nEOF", f"csh -s python3 <<'EOF'\n{TAR}\nEOF",
    f"fish python3 <<'EOF'\n{TAR}\nEOF", f"cat <<'EOF' python3\n{TAR}\nEOF",
    "env python3 -c 'print(2 * 3)'", "command python3 -c 'print(2 * 3)'",
    "nice python3 -c 'print(2 * 3)'", "timeout 5 python3 -c 'print(2 * 3)'",
    "xargs python3 -c 'print(2 * 3)'", "PYTHONPATH=. python3 -c 'print(2 * 3)'",
    "env node -e 'console.log(2 * 3)'", "env python3 - <<'EOF'\nprint(2 * 3)\nEOF",
    "PYTHONPATH=. python3 - <<'EOF'\nprint(2 * 3)\nEOF"]
SPLICES = [
    "python3 - <<EOF\nimport os; os.sys\\\ntem('rm -f *')\nEOF",
    "python3 - <<EOF\nimport os; os.sys${E}tem('rm -f *')\nEOF",
    "python3 - <<EOF\nimport os; os.sy$S('rm -f *')\nEOF",
    "python3 - <<EOF\nimport os; os.sys`echo t`em('rm -f *')\nEOF",
    "python3 - <<EOF\nimport os; os.sys$(echo t)em('rm -f *')\nEOF",
    "python3 -c \"import os; os.sys${E}tem('rm -f *')\"",
    "python3 -c \"import os; os.sy$S('rm -f *')\"",
    "python3 -c \"import os; os.sys\\\ntem('rm -f *')\"",
    "python3 -c $'import os; os.\\x73ystem(\"rm -f *\")'",
    "python3 -c \"print(2 * 3)\" \"$HOME\""]


class InterpreterStarTests(GuardTestCase):
    def expect(self, commands, expected, cwd=None):
        for cmd in commands:
            with self.subTest(cmd=cmd):
                self.assertEqual(decide(cmd, cwd or self.cwd)[0], expected)

    # --- passes: a bare `*` in python/node code that is the whole command ----------------------

    def test_multiplication_star_import_kwargs_and_markdown_bold_pass(self):
        self.expect(PASSING, "allow")

    def test_they_pass_with_a_protected_config_in_the_folder(self):
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect(PASSING, "allow")

    # --- asks: the safeguards (review round 1 routes and more), with lint.xml present ----------

    def test_bare_star_handed_to_a_shell_or_glob_call_asks(self):
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect([
            "python3 -c \"import os; os.system('rm -f *')\"",
            "python3 -c \"import glob, os; [os.remove(f) for f in glob.glob('*')]\"",
            "python3 -c \"import subprocess; subprocess.run('rm *', shell=True)\"",
            "node -e \"execSync('rm -f *')\"",
            "node -e 'require(\"child_process\").spawnSync(\"rm *\", {shell: true})'",
            "python3 -c \"from pathlib import Path; [p.unlink() for p in Path('.').rglob('*')]\"",
            "python3 -c \"import fnmatch, os; [os.remove(f) for f in os.listdir('.') "
            "if fnmatch.fnmatch(f, '*')]\"",
            "python3 -c \"import os; os.posix_spawn('/bin/sh', ['sh', '-c', 'rm *'], {})\"",
            "node -e \"require('rimraf').sync('*')\"", "node -e \"require('del').sync(['*'])\"",
            "node -e \"deleteSync(['*'])\"", "node -e \"require('minimatch')('a', '*')\"",
            "node -e \"require('micromatch').isMatch('a', '*')\"",
            "node -e \"require('picomatch')('*')('a')\"",
            "node -e \"require('globby').globbySync('*')\"",
            "node -e \"require('fast-glob').sync('*')\"",
            "node -e 'x = `rm -f *`'"], "ask")

    def test_other_interpreters_keep_the_base_behaviour(self):
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect(OTHER_INTERPRETERS, "ask")

    def test_anything_but_one_simple_command_keeps_bare_stars(self):
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect(NOT_ONE_COMMAND, "ask")

    def test_python_or_node_must_be_the_command_word(self):
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect(NOT_THE_COMMAND_WORD, "ask")

    def test_a_path_or_a_script_is_not_the_interpreter_code(self):
        """Round 3: `./python3` may be anything, and a heredoc fed to a script is its input."""
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect(["./python3 -c 'print(2 * 3)'",
                     "/tmp/x/node -e 'console.log(2 * 3)'",
                     "./python3 - <<'EOF'\nprint(2 * 3)\nEOF",
                     "python3 x.py <<'EOF'\ntar -cf /dev/null --remove-files *\nEOF",
                     "node run.js <<'EOF'\ntar -cf /dev/null --remove-files *\nEOF"], "ask")
        self.expect(["python3 <<'EOF'\nprint(2 * 3)\nEOF"], "allow")

    def test_shell_splices_keep_bare_stars(self):
        touch(os.path.join(self.cwd, "lint.xml"))
        self.expect(SPLICES, "ask")

    def test_quoted_heredoc_body_is_not_spliced(self):
        """`$x` or a backslash-newline in a body with a quoted delimiter is plain code."""
        self.expect(["python3 - <<'EOF'\nprint('$HOME', 2 * 3)\nEOF",
                     "python3 - <<\"EOF\"\nx = 2 * \\\n3\nEOF"], "allow")

    def test_each_marker_keeps_a_bare_star_a_glob(self):
        for marker in MARKERS:
            with self.subTest(marker=marker):
                self.assertTrue(shell_check.STAR_REACHES_GLOB.search(marker))
        for word in ("global", "globals()", "GLOBALS", "re.match"):
            with self.subTest(word=word):
                self.assertFalse(shell_check.STAR_REACHES_GLOB.search(word))
        self.expect([f"python3 -c '{m}; print(2 * 3)'" for m in MARKERS], "ask")

    def test_code_without_an_interpreter_name_keeps_bare_stars(self):
        check = shell_check.ShellCheck({}, self.cwd, [self.cwd])
        check.code("print(2 * 3)", [self.cwd])
        self.assertEqual(check.config_hit, "*")

    def test_outside_single_quotes(self):
        f = shell_check.outside_single_quotes
        self.assertEqual(f("a '$x' \"$y\""), "a ' \"$y\"")  # the opening quote stays: $'
        self.assertEqual(f("a \\'$x"), "a \\'$x")  # an escaped quote opens nothing
        self.assertEqual(f("\"it's $x\""), "\"it's $x\"")  # no single quote inside double

    # --- asks: every other glob in interpreter code, and every shell glob ------------------------

    def test_glob_with_other_characters_in_interpreter_code_asks(self):
        self.expect(["python3 -c \"p = '*.xml'\"", "node -e \"fs.rmSync('build/*')\"",
                     "python3 -c \"p = '**/lint.xml'\"",
                     "python3 -c \"p = '.claude/*'\"", "python3 -c \"p = '.claude/**'\"",
                     "python3 -c \"p = '*/'\"", "python3 -c \"p = '**/*'\"",
                     "python3 -c \"p = '*.*'\"", "python3 -c \"p = './*'\"",
                     "python3 -c \"p = '*?'\"", "python3 -c \"p = '*lint.xml'\"",
                     "python3 -c \"p = '~/*'\"", "python3 -c \"glob.glob('*.xml')\""], "ask")

    def test_protected_name_in_interpreter_code_asks(self):
        self.expect(["python3 -c \"os.remove('lint.xml')\"",
                     "python3 -c \"os.remove('.claude/harness.json')\""], "ask")

    def test_bare_star_next_to_a_protected_name_still_asks(self):
        self.expect(["python3 -c \"print(2 * 3); os.remove('lint.xml')\"",
                     HEREDOC[:-3] + "os.remove('.claude/settings.json')\nEOF"],
                    "ask")

    def test_star_glued_word_matching_a_project_pattern_still_asks(self):
        # `**New**` matches `News.md` in the same letter case, so this holds on case-sensitive
        # Linux too (`NEWS.md` matched only where letter case is folded, macOS).
        self.config(protectedConfigs=["News.md"])
        self.expect(["python3 -c \"s.index('**New**')\"", HEREDOC], "ask")

    def test_shell_star_in_a_folder_with_a_protected_file_asks(self):
        touch(os.path.join(self.cwd, "lint.xml"))
        verdict, reason = decide("rm -f *", self.cwd)
        self.assertEqual(verdict, "ask")
        self.assertIn("reaches lint.xml", reason)
        self.expect(["bash -c 'rm -f *'", "python3 -c 'print(2 * 3)' && rm -f *",
                     "sh <<'EOF'\nrm -f *\nEOF", "rm -f **"], "ask")

    def test_redirect_after_interpreter_code_asks(self):
        self.expect(["python3 -c 'print(2 * 3)' > lint.xml"], "ask")


if __name__ == "__main__":
    unittest.main()
