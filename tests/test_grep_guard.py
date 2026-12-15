"""CH-53: the guard checks the Grep tool for credential paths.

Grep shows file contents, and it searches a gitignored file when its path is passed directly
(Claude Code tools-reference, "Grep tool behavior"), or when a glob includes it (a ripgrep --glob
include overrides .gitignore). hooks.json now matches `Grep` with the same `onFailure: block` as
the other guard hooks, and guard.py's "grep" mode gives the tool's `path` the Read guard's
decision (built-in credential paths and protectedPaths), blocks a `glob` that names credential
files and asks for one that reaches them. A folder search with no glob, or no path, passes. Bad
input asks, as for Read (CH-44).
On the base there was no Grep hook, and guard.py let a "grep" call through unchecked.
Run: python3 -m unittest tests.test_grep_guard"""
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
import guard as g  # noqa: E402
import shell_check  # noqa: E402

BOM = chr(0xFEFF)  # JavaScript's \s takes it, Python's does not (round 2)


def run_guard(mode, payload=None, raw=None, env=None, script=GUARD):
    """(decision, stdout JSON or None, stderr) of the guard run as the hook runs it."""
    base = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    base.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}, **(env or {}))
    text = raw if raw is not None else json.dumps(payload)
    proc = subprocess.run([sys.executable, "-I", script, mode], input=text, capture_output=True,
                          text=True, timeout=30, env=base)
    if proc.returncode == 2:
        return "block", None, proc.stderr
    if proc.returncode != 0:
        raise AssertionError(f"unexpected exit {proc.returncode}: {proc.stderr}")
    if not proc.stdout.strip():
        return "allow", None, proc.stderr
    answer = json.loads(proc.stdout)  # exactly one JSON object
    return (answer.get("hookSpecificOutput", {}).get("permissionDecision", "allow"), answer,
            proc.stderr)


def reason_of(answer):
    return answer["hookSpecificOutput"]["permissionDecisionReason"]


class TempProject(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cwd = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(self.cwd, ".claude"))
        os.makedirs(os.path.join(self.cwd, "src"))
        self.markers = os.path.join(self.tmp, "markers")  # TMPDIR for the guard: fresh markers
        os.makedirs(self.markers)
        self.env = {"TMPDIR": self.markers}

    def write_config(self, cfg):
        with open(os.path.join(self.cwd, ".claude", "harness.json"), "w") as f:
            f.write(cfg if isinstance(cfg, str) else json.dumps(cfg))

    def grep(self, **tool_input):
        tool_input.setdefault("pattern", "TOKEN")
        return run_guard("grep", {"tool_input": tool_input, "cwd": self.cwd}, env=self.env)

    def decide(self, **tool_input):
        return self.grep(**tool_input)[0]

    def main(self, tool_input, patches=()):
        """guard.main in this process, as the hook runs it. Returns (decision, stdout JSON)."""
        out = io.StringIO()
        payload = {"tool_input": dict({"pattern": "TOKEN"}, **tool_input), "cwd": self.cwd}
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(mock.patch.object(g.sys, "argv", ["guard.py", "grep"]))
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


class HooksJsonTests(unittest.TestCase):
    def test_grep_is_guarded_and_blocks_on_failure(self):
        # Base: no Grep entry, so a Grep call never reached the guard.
        with open(HOOKS_JSON) as f:
            entries = json.load(f)["hooks"]["PreToolUse"]
        (entry,) = [e for e in entries if e["matcher"] == "Grep"]
        (hook,) = entry["hooks"]
        self.assertEqual(hook, {
            "type": "command", "timeout": 10, "onFailure": "block",
            "command": 'python3 -I "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/guard.py" grep'})
        self.assertNotIn("Glob", [e["matcher"] for e in entries])  # file names only: unguarded


class PathTests(TempProject):
    def test_a_credential_path_blocks(self):
        home = os.path.join(self.tmp, "home")
        for path in (".env", ".env.local", "id_rsa", "src/id_ed25519",
                     os.path.join(home, ".ssh", "id_ecdsa"), os.path.join(self.cwd, ".env"),
                     "certs/server.pem", "AuthKey_AB.p8", "gcp-service-account.json",
                     "~/.ssh/id_rsa"):
            with self.subTest(path=path):
                got, _, err = self.grep(path=path, output_mode="content")
                self.assertEqual(got, "block")
                self.assertIn("protected credential", err)

    def test_a_protected_paths_file_blocks(self):
        self.write_config({"protectedPaths": ["secret/**", "config/prod.yaml"]})
        for path in ("secret/a.txt", "config/prod.yaml", os.path.join(self.cwd, "secret/b")):
            with self.subTest(path=path):
                self.assertEqual(self.decide(path=path), "block")
        self.assertEqual(self.decide(path="config/dev.yaml"), "allow")

    def test_a_folder_a_normal_file_or_no_path_passes(self):
        for tool_input in ({}, {"path": "src"}, {"path": "."}, {"path": self.cwd},
                           {"path": ""}, {"path": "README.md"}, {"path": "src/app.py"},
                           {"path": ".env.example"}, {"path": "id_rsa.pub"},
                           {"path": "src", "output_mode": "content", "-i": True},
                           {"path": "src", "glob": "*.py"}):
            with self.subTest(tool_input=tool_input):
                got, answer, _ = self.grep(**tool_input)
                self.assertEqual((got, answer), ("allow", None))

    def test_builtin_paths_block_before_the_config_loads(self):
        # As the Read guard (CH-44): a config that fails to load cannot turn this into an ask.
        boom = mock.patch.object(g, "load_config", side_effect=AssertionError("config first"))
        for tool_input in ({"path": ".env"}, {"path": "src", "glob": ".env*"}):
            with self.subTest(tool_input=tool_input):
                self.assertEqual(self.main(tool_input, [boom])[0], "block")

    def test_case_folds_where_the_file_system_ignores_case(self):
        for folds, expected in ((True, "block"), (False, "allow")):
            with self.subTest(folds=folds):
                patches = [mock.patch.object(g, "set_case_folding", lambda cwd: None),
                           mock.patch.object(shell_check, "CASE_INSENSITIVE", folds)]
                self.assertEqual(self.main({"path": ".ENV"}, patches)[0], expected)
                self.assertEqual(self.main({"glob": ".ENV*"}, patches)[0], expected)


class GlobTests(TempProject):
    def test_a_glob_that_names_credential_files_blocks(self):
        for glob in (".env", ".env*", ".env.*", "**/.env", "src/**/.env*", "*.pem", "*.p12",
                     "id_*", "id_rsa*", "*service-account*.json", "{.env,*.py}", "*.{py,pem}",
                     "*.py,.env", "*.py .env", ".e?v", ".en[v]", ".en[!x]", ".en[^x]",
                     "\\.env*", "*.env", "[abc .env", ".env.local", "*_rsa",
                     # Claude Code 2.1.326 splits at JavaScript \s (U+FEFF too), then at commas
                     # in a piece without both { and } (round 2)
                     "*.py,.env* x", "*.md *.py,.env* *.txt", "*.py" + BOM + ".env*"):
            with self.subTest(glob=glob):
                got, _, err = self.grep(path="src", glob=glob)
                self.assertEqual(got, "block")
                self.assertIn("credential", err)

    def test_a_glob_for_protected_paths_blocks(self):
        self.write_config({"protectedPaths": ["keys/**", "**/*.yaml", "config/prod.ini"]})
        # rg -g matches a glob with no / against the base name at any depth (round 2)
        for glob in ("keys/*", "keys/prod.txt", "*.yaml", "deploy/*.yaml", "prod.ini",
                     "prod.*", "**/prod.ini"):
            with self.subTest(glob=glob):
                self.assertEqual(self.decide(glob=glob), "block")
        self.assertEqual(self.decide(glob="*.yml"), "allow")
        got, answer, _ = self.grep(glob="*.ini")  # every .ini file, prod.ini among them
        self.assertEqual(got, "ask")
        self.assertIn("prod.ini", reason_of(answer))

    def test_a_broad_glob_asks(self):
        # Round 2: a --glob include overrides .gitignore and the hidden-file rule in ripgrep, so a
        # glob that matches plain names and credential names reaches a gitignored .env; so does
        # one that matches only a name made up from a wildcard pattern (`*.p*` for `*.pem`), or
        # one with fewer than 3 literal characters (`*.e*`). Base and round 1: allowed or blocked.
        for glob in ("*", "**", "**/*", "*.*", ".*", "src/**", "*.json", "*.local",
                     "*.production", "*.development", "*.p*", "*.k*", "*key*", "*.e*", "*.j*",
                     "*.p?", "*account*", "*.{local,py}", ".github/**",
                     # round 3: `service-account.json` (* as nothing) and more .env.* names
                     "service-account*", "*-account.json", "*account.json", "*.staging",
                     "*.prod", "*.dev", "*test*"):
            with self.subTest(glob=glob):
                got, answer, _ = self.grep(glob=glob)
                self.assertEqual(got, "ask")
                self.assertIn("gitignored", reason_of(answer))

    def test_a_plain_glob_passes(self):
        for glob in ("*.py", "*.ts", "**/*.md", "src/**/*.tsx", "*.{js,ts}", "*.[jt]s",
                     "*.md", "*.pub", "*.example", ".env.example", "README*", "*.txt",
                     "{a,b}/*.go", "\\{x\\}", "a}b,c", "*.py *.ts", "*.py,*.ts", "test_*.py"):
            with self.subTest(glob=glob):
                got, answer, _ = self.grep(glob=glob)
                self.assertEqual((got, answer), ("allow", None))

    def test_a_glob_it_cannot_read_asks(self):
        for glob in ("[abc", "{a,b", "a{b/c,d}", "x[a/b]", "abc\\", "a" * 1025,
                     "{a,b}{c,d}{e,f}{g,h}{i,j}{k,l}{m,n}{o,p}{q,r}"):
            with self.subTest(glob=glob[:40]):
                got, answer, _ = self.grep(glob=glob)
                self.assertEqual(got, "ask")
                self.assertIn("could not be checked", reason_of(answer))

    def test_glob_names(self):
        self.assertEqual(g.glob_names("src/*.{py,pem}"), {"*.py", "*.pem"})
        self.assertEqual(g.glob_names("{a,b}/c"), {"c"})
        self.assertEqual(g.glob_names("\\*x\\{"), {"[*]x{"})
        self.assertEqual(g.glob_names("[^a]b"), {"[!a]b"})
        self.assertEqual(g.glob_names("[]x]"), {"[]x]"})
        self.assertEqual(g.glob_names("{a,{b,c}}d"), {"ad", "bd", "cd"})

    def test_glob_pieces_split_as_claude_code_does(self):
        pieces = g.glob_pieces("*.md *.py,.env* {a,b}")
        for piece in ("*.md", "*.py", ".env*", "{a,b}"):
            self.assertIn(piece, pieces)
        self.assertNotIn("a", g.glob_pieces("{a,b}"))  # kept whole: it has both { and }
        self.assertIn(".env*", g.glob_pieces("x" + BOM + ".env*"))


class BadInputTests(TempProject):
    def test_tool_input_that_is_not_an_object_asks(self):
        for tool_input in (None, [], "src", 0, True):
            with self.subTest(tool_input=tool_input):
                got, answer, _ = run_guard("grep", {"tool_input": tool_input, "cwd": self.cwd},
                                           env=self.env)
                self.assertEqual(got, "ask")
                self.assertIn("tool_input", reason_of(answer))

    def test_path_or_glob_that_is_not_a_string_asks(self):
        for field in ("path", "glob"):
            for value in (None, 0, 1.5, False, [], [".env"], {}, {"a": "b"}):
                with self.subTest(field=field, value=value):
                    got, answer, _ = self.grep(**{field: value})
                    self.assertEqual(got, "ask")
                    reason = reason_of(answer)
                    self.assertIn(f"tool_input.{field}", reason)
                    self.assertIn("not a string", reason)

    def test_unreadable_hook_input_asks(self):
        for raw in ("", "{not json", "[1, 2]", "null"):
            with self.subTest(raw=raw):
                got, answer, _ = run_guard("grep", raw=raw, env=self.env)
                self.assertEqual(got, "ask")
                self.assertIn("hook input", reason_of(answer))

    def test_an_unusable_config_asks_and_a_block_stays_a_block(self):
        self.write_config("{not json")
        got, answer, _ = self.grep(path="src")
        self.assertEqual(got, "ask")
        self.assertIn("Grep", reason_of(answer))
        self.assertEqual(self.decide(path=".env"), "block")

    def test_a_crash_asks(self):
        for effect in (RuntimeError("boom"), KeyError("k"), RecursionError()):
            with self.subTest(effect=type(effect).__name__):
                got, answer = self.main({"path": "src"},
                                        [mock.patch.object(g, "guard_grep", side_effect=effect)])
                self.assertEqual(got, "ask")
                self.assertIn("hook crashed", answer["systemMessage"])

    def test_a_guard_that_cannot_load_asks(self):
        # Base: guard_unavailable listed bash, read and edit by name; grep only got a warning.
        scripts = os.path.join(self.tmp, "scripts")
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        os.remove(os.path.join(scripts, "shell_scan.py"))
        got, answer, _ = run_guard("grep", {"tool_input": {"path": "src"}, "cwd": self.cwd},
                                   env=self.env, script=os.path.join(scripts, "guard.py"))
        self.assertEqual(got, "ask")
        self.assertIn("could not load", reason_of(answer))


if __name__ == "__main__":
    unittest.main()
