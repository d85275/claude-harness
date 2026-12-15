"""CH-56: the credential rule sees every grep spelling, and the edit guard sees NotebookEdit.

Bash: `egrep`, `fgrep`, `zgrep` and `ugrep` are read verbs of the credential rule, as `grep` and
`rg` already were, so `egrep TOKEN .env` blocks (base: allowed). In Claude's shell `grep` runs an
embedded ugrep (Claude Code tools-reference, Glob tool behavior), so `ugrep` can be typed too.
`egrep` and `fgrep` (grep -E, grep -F) also get grep's search-pattern rule (CH-46): `egrep '.env'
README.md` passes. `zgrep` and `ugrep` are not narrowed: every word is read.

NotebookEdit: hooks.json now matches `Edit|Write|MultiEdit|NotebookEdit` (base: no NotebookEdit,
so the guard never ran for it). The tool's path is `notebook_path` (Claude Code permissions docs:
"`notebook_path` for NotebookEdit"). A notebook at a credential path blocks, built-in paths before
the config loads; a protected config or the board's hooks folder asks, as for Edit; a normal
notebook passes; bad notebook input asks. Edit and Write decide as before.

BaseCorpusDiffTests compares every decision with the base guard when DEV_HARNESS_BASE_SCRIPTS
names the base's hooks/scripts folder (unpacked with `git archive`); otherwise it is skipped.
Run: python3 -m unittest tests.test_grep_spellings_notebook"""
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
HOOKS_JSON = os.path.join(HERE, "..", "hooks", "hooks.json")
if HERE not in sys.path:  # also when run as a script with python3 -I (decisions mode)
    sys.path.insert(0, HERE)

GREP_SPELLINGS = ("egrep", "fgrep", "zgrep", "ugrep")
# (command, decision) for the Bash credential rule; {v} is each of GREP_SPELLINGS.
BASH_CASES = [
    ("{v} TOKEN .env", "block"),
    ("{v} -n TOKEN .env.local", "block"),
    ("{v} TOKEN id_rsa", "block"),
    ("{v} BEGIN ~/.ssh/id_rsa", "block"),
    ("{v} -i token config/id_ed25519", "block"),
    ("{v} TOKEN certs/server.pem", "block"),
    ("/usr/bin/{v} TOKEN .env", "block"),
    ("{v} TOKEN README.md .env", "block"),
    ("cat README.md | {v} TOKEN .env", "block"),
    ("x=$({v} TOKEN .env)", "block"),
    ("{v} TOKEN README.md", "allow"),
    ("{v} -n TOKEN src/app.py docs/setup.md", "allow"),
    ("{v} TOKEN .env.example", "allow"),
    ("{v} ssh-rsa id_rsa.pub", "allow"),
    ("{v} -rn TOKEN .", "allow"),  # owner, 2026-12-15: recursive searches stay unguarded
]
# Search patterns that name a credential path: egrep and fgrep pass as grep does (CH-46),
# zgrep and ugrep read every word.
PATTERN_CASES = [
    ("egrep '.env' README.md", "allow"),
    ("fgrep '.env' README.md", "allow"),
    ("egrep -n -e '.env' -e 'id_rsa' docs/setup.md", "allow"),
    ("egrep '.env' .env", "block"),
    ("fgrep -e x -- .env", "block"),
    ("egrep README.md -e '.env'", "block"),
    ("egrep -f .env README.md", "block"),
    ("zgrep '.env' notes.gz", "block"),
    ("ugrep '.env' README.md", "block"),
]


def bash_cases():
    cases = [(c.format(v=v), d) for c, d in BASH_CASES for v in GREP_SPELLINGS]
    return cases + PATTERN_CASES


# (name, hook input without cwd) for the edit mode; the decision each one gets is in EDIT_CASES.
EDIT_CASES = [
    ("notebook .env", {"tool_name": "NotebookEdit",
                       "tool_input": {"notebook_path": ".env", "new_source": "x = 1"}}, "block"),
    ("notebook id_rsa", {"tool_name": "NotebookEdit",
                         "tool_input": {"notebook_path": "keys/id_rsa", "new_source": ""}},
     "block"),
    ("notebook .env.local", {"tool_name": "NotebookEdit",
                             "tool_input": {"notebook_path": "app/.env.local",
                                            "new_source": "", "edit_mode": "delete",
                                            "cell_id": "a1"}}, "block"),
    ("notebook settings", {"tool_name": "NotebookEdit",
                           "tool_input": {"notebook_path": ".claude/settings.json",
                                          "new_source": "{}"}}, "ask"),
    ("notebook hooks folder", {"tool_name": "NotebookEdit",
                               "tool_input": {"notebook_path": ".git/dev-harness/hooks/a.ipynb",
                                              "new_source": ""}}, "ask"),
    ("notebook plain", {"tool_name": "NotebookEdit",
                        "tool_input": {"notebook_path": "analysis.ipynb", "new_source": "x = 1",
                                       "cell_id": "c1", "cell_type": "code",
                                       "edit_mode": "replace"}}, "allow"),
    ("notebook example", {"tool_name": "NotebookEdit",
                          "tool_input": {"notebook_path": "nb/.env.example",
                                         "new_source": ""}}, "allow"),
    ("notebook no path", {"tool_name": "NotebookEdit", "tool_input": {"new_source": "x"}}, "ask"),
    ("notebook empty path", {"tool_name": "NotebookEdit",
                             "tool_input": {"notebook_path": "", "new_source": "x"}}, "ask"),
    ("notebook file_path", {"tool_name": "NotebookEdit",
                            "tool_input": {"file_path": "analysis.ipynb", "new_source": "x"}},
     "ask"),
    ("notebook null path", {"tool_name": "NotebookEdit",
                            "tool_input": {"notebook_path": None, "new_source": "x"}}, "ask"),
    ("notebook list path", {"tool_name": "NotebookEdit",
                            "tool_input": {"notebook_path": [".env"], "new_source": "x"}}, "ask"),
    ("notebook number path", {"tool_name": "NotebookEdit",
                              "tool_input": {"notebook_path": 7, "new_source": "x"}}, "ask"),
    ("notebook object path", {"tool_name": "NotebookEdit",
                              "tool_input": {"notebook_path": {"a": "b"}, "new_source": "x"}},
     "ask"),
    ("notebook input list", {"tool_name": "NotebookEdit", "tool_input": ["analysis.ipynb"]},
     "ask"),
    ("notebook input null", {"tool_name": "NotebookEdit", "tool_input": None}, "ask"),
    # Edit, Write and MultiEdit decide as on the base
    ("edit .env", {"tool_name": "Edit", "tool_input": {"file_path": ".env", "old_string": "A=1",
                                                       "new_string": "A=2"}}, "allow"),
    ("write .env", {"tool_name": "Write", "tool_input": {"file_path": ".env",
                                                         "content": "A=1\n"}}, "allow"),
    ("edit settings", {"tool_name": "Edit",
                       "tool_input": {"file_path": ".claude/settings.json", "old_string": "a",
                                      "new_string": "b"}}, "ask"),
    ("edit noqa", {"tool_name": "Edit", "tool_input": {"file_path": "src/a.py", "old_string": "x",
                                                       "new_string": "x  # noqa"}}, "ask"),
    ("edit plain", {"tool_name": "Edit", "tool_input": {"file_path": "src/a.py",
                                                        "old_string": "x", "new_string": "y"}},
     "allow"),
    ("multiedit plain", {"tool_name": "MultiEdit",
                         "tool_input": {"file_path": "src/a.py",
                                        "edits": [{"old_string": "x", "new_string": "y"}]}},
     "allow"),
    ("edit hooks folder", {"tool_name": "Edit",
                           "tool_input": {"file_path": ".git/dev-harness/hooks/pre-commit",
                                          "old_string": "x", "new_string": "y"}}, "ask"),
]


def base_env(markers):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "TMPDIR": markers})
    return env


def run_guard(mode, payload, markers, scripts=SCRIPTS):
    """(decision, stdout JSON or None, stderr) of guard.py run as the hook runs it."""
    proc = subprocess.run([sys.executable, "-I", os.path.join(scripts, "guard.py"), mode],
                          input=json.dumps(payload), capture_output=True, text=True, timeout=30,
                          env=base_env(markers))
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

    def write_config(self, cfg):
        with open(os.path.join(self.cwd, ".claude", "harness.json"), "w") as f:
            f.write(cfg if isinstance(cfg, str) else json.dumps(cfg))

    def edit(self, payload):
        return run_guard("edit", dict(payload, cwd=self.cwd), self.markers)

    def notebook(self, path, **extra):
        tool_input = dict({"notebook_path": path, "new_source": "x = 1"}, **extra)
        return self.edit({"tool_name": "NotebookEdit", "tool_input": tool_input})


sys.path.insert(0, os.path.abspath(SCRIPTS))
import guard as g  # noqa: E402
import bash_rules  # noqa: E402
import shell_check  # noqa: E402

GUARD_MODULES = ("guard", "bash_rules", "shell_check", "shell_scan", "harness_config",
                 "reviewer_rules")


def bash_decision(cmd, cwd, cfg=None):
    result = bash_rules.check(cmd, cfg if cfg is not None else {}, cwd, [])
    return result[0] if result else "allow"


class GrepSpellingTests(TempProject):
    def test_each_spelling_reads_credentials_and_passes_normal_files(self):
        for cmd, expected in bash_cases():
            with self.subTest(cmd=cmd):
                self.assertEqual(bash_decision(cmd, self.cwd), expected)

    def test_the_block_message_names_the_path(self):
        for v in GREP_SPELLINGS:
            with self.subTest(verb=v):
                decision, message = bash_rules.check(f"{v} TOKEN .env", {}, self.cwd, [])
                self.assertEqual(decision, "block")
                self.assertIn("protected credential path (.env)", message)

    def test_protected_paths_count_for_each_spelling(self):
        cfg = {"protectedPaths": ["config/prod.yaml"]}
        for v in GREP_SPELLINGS:
            with self.subTest(verb=v):
                self.assertEqual(bash_decision(f"{v} TOKEN config/prod.yaml", self.cwd, cfg),
                                 "block")
                self.assertEqual(bash_decision(f"{v} TOKEN config/dev.yaml", self.cwd, cfg),
                                 "allow")

    def test_end_to_end(self):
        for v in GREP_SPELLINGS:
            with self.subTest(verb=v):
                payload = {"tool_input": {"command": f"{v} TOKEN .env"}, "cwd": self.cwd}
                got, _, err = run_guard("bash", payload, self.markers)
                self.assertEqual(got, "block")
                self.assertIn("credential", err)
                payload = {"tool_input": {"command": f"{v} TOKEN README.md"}, "cwd": self.cwd}
                self.assertEqual(run_guard("bash", payload, self.markers)[:2], ("allow", None))

    def test_read_verbs_and_narrowed_searchers(self):
        self.assertTrue({"grep", "rg", *GREP_SPELLINGS} <= bash_rules.READ_VERBS)
        # every narrowed searcher is a read verb, and only grep-like ones share grep's list
        self.assertLessEqual(set(bash_rules.CREDENTIAL_SEARCHERS), bash_rules.READ_VERBS)
        self.assertEqual(set(bash_rules.CREDENTIAL_SEARCHERS), {"grep", "egrep", "fgrep", "rg"})


class HooksJsonTests(unittest.TestCase):
    def test_notebook_edit_is_guarded_and_blocks_on_failure(self):
        # Base: the matcher was Edit|Write|MultiEdit, so a NotebookEdit call never reached the
        # guard. MultiEdit stays for older Claude Code versions.
        with open(HOOKS_JSON) as f:
            entries = json.load(f)["hooks"]["PreToolUse"]
        (entry,) = [e for e in entries if "NotebookEdit" in e["matcher"]]
        self.assertEqual(entry["matcher"].split("|"), ["Edit", "Write", "MultiEdit",
                                                       "NotebookEdit"])
        (hook,) = entry["hooks"]
        self.assertEqual(hook, {
            "type": "command", "timeout": 10, "onFailure": "block",
            "command": 'python3 -I "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/guard.py" edit'})


class NotebookEditTests(TempProject):
    def test_a_credential_notebook_blocks(self):
        home = os.path.join(self.tmp, "home")
        for path in (".env", "app/.env.production", "id_rsa", os.path.join(self.cwd, ".env"),
                     os.path.join(home, ".ssh", "id_ed25519"), "~/.ssh/id_rsa",
                     "certs/server.pem", "gcp-service-account.json"):
            with self.subTest(path=path):
                got, _, err = self.notebook(path)
                self.assertEqual(got, "block")
                self.assertIn("NotebookEdit", err)
                self.assertIn("protected credential", err)

    def test_a_protected_paths_notebook_blocks(self):
        self.write_config({"protectedPaths": ["secret/**"]})
        for path in ("secret/model.ipynb", os.path.join(self.cwd, "secret", "x.ipynb")):
            with self.subTest(path=path):
                self.assertEqual(self.notebook(path)[0], "block")
        self.assertEqual(self.notebook("public/model.ipynb")[:2], ("allow", None))

    def test_a_protected_config_or_hooks_folder_asks_as_for_edit(self):
        self.write_config({"protectedConfigs": ["notebooks/thresholds.ipynb"]})
        for path, words in ((".claude/settings.json", "protected config"),
                            ("notebooks/thresholds.ipynb", "protected config"),
                            (".git/dev-harness/hooks/x.ipynb", "hooks folder")):
            with self.subTest(path=path):
                got, answer, _ = self.notebook(path)
                self.assertEqual(got, "ask")
                self.assertIn(words, reason_of(answer))
                edit = {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": "a",
                                                            "new_string": "b"}}
                self.assertEqual(self.edit(edit)[0], "ask")  # the same decision for Edit

    def test_a_normal_notebook_passes(self):
        for path, extra in (("analysis.ipynb", {}),
                            (os.path.join(self.cwd, "nb", "model.ipynb"), {"cell_id": "a1"}),
                            ("nb/.env.example", {}), ("id_rsa.pub", {}),
                            ("analysis.ipynb", {"edit_mode": "insert", "cell_type": "code"}),
                            ("analysis.ipynb", {"edit_mode": "delete", "cell_id": "a1"})):
            with self.subTest(path=path, extra=extra):
                self.assertEqual(self.notebook(path, **extra)[:2], ("allow", None))

    def test_bad_notebook_input_asks(self):
        for value in (None, 0, 1.5, False, [], [".env"], {}, {"a": "b"}):
            with self.subTest(value=value):
                got, answer, _ = self.notebook(value)
                self.assertEqual(got, "ask")
                self.assertIn("tool_input.notebook_path", reason_of(answer))
                self.assertIn("not a string", reason_of(answer))
        for tool_input in ({"new_source": "x"}, {"notebook_path": "", "new_source": "x"},
                           {"file_path": "analysis.ipynb", "new_source": "x"}):
            with self.subTest(tool_input=tool_input):
                got, answer, _ = self.edit({"tool_name": "NotebookEdit",
                                            "tool_input": tool_input})
                self.assertEqual(got, "ask")
                self.assertIn("no tool_input.notebook_path", reason_of(answer))
        for tool_input in (None, [], "analysis.ipynb", 0):
            with self.subTest(tool_input=tool_input):
                got, answer, _ = self.edit({"tool_name": "NotebookEdit",
                                            "tool_input": tool_input})
                self.assertEqual(got, "ask")
                self.assertIn("tool_input", reason_of(answer))

    def test_a_bad_cwd_still_blocks_a_credential_notebook(self):
        payload = {"tool_name": "NotebookEdit", "cwd": ["x"],
                   "tool_input": {"notebook_path": ".env", "new_source": "x"}}
        self.assertEqual(run_guard("edit", payload, self.markers)[0], "block")
        payload["tool_input"]["notebook_path"] = "analysis.ipynb"
        got, answer, _ = run_guard("edit", payload, self.markers)
        self.assertEqual(got, "ask")
        self.assertIn("cwd", reason_of(answer))

    def test_an_unusable_config_asks_and_a_block_stays_a_block(self):
        self.write_config("{not json")
        got, answer, _ = self.notebook("analysis.ipynb")
        self.assertEqual(got, "ask")
        self.assertIn("harness.json", reason_of(answer))
        self.assertEqual(self.notebook(".env")[0], "block")

    def main(self, payload, patches=()):
        """guard.main in this process, as the hook runs it: (decision, stdout JSON)."""
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(mock.patch.object(g.sys, "argv", ["guard.py", "edit"]))
            stack.enter_context(mock.patch.object(
                g.sys, "stdin", io.StringIO(json.dumps(dict(payload, cwd=self.cwd)))))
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

    def test_builtin_paths_block_before_the_config_loads(self):
        # As the Read and Grep guards (CH-44, CH-53): a config that fails to load cannot turn
        # this block into an ask.
        boom = mock.patch.object(g, "load_config", side_effect=AssertionError("config first"))
        payload = {"tool_name": "NotebookEdit",
                   "tool_input": {"notebook_path": ".env", "new_source": "x"}}
        self.assertEqual(self.main(payload, [boom])[0], "block")
        payload["tool_input"]["notebook_path"] = "analysis.ipynb"
        got, answer = self.main(payload, [boom])
        self.assertEqual(got, "ask")
        self.assertIn("hook crashed", answer["systemMessage"])

    def test_a_crash_asks(self):
        for effect in (RuntimeError("boom"), KeyError("k"), RecursionError()):
            with self.subTest(effect=type(effect).__name__):
                got, answer = self.main(
                    {"tool_name": "NotebookEdit",
                     "tool_input": {"notebook_path": "analysis.ipynb", "new_source": "x"}},
                    [mock.patch.object(g, "guard_edit", side_effect=effect)])
                self.assertEqual(got, "ask")
                self.assertIn("hook crashed", answer["systemMessage"])

    def test_case_folds_where_the_file_system_ignores_case(self):
        payload = {"tool_name": "NotebookEdit",
                   "tool_input": {"notebook_path": ".ENV", "new_source": "x"}}
        for folds, expected in ((True, "block"), (False, "allow")):
            with self.subTest(folds=folds):
                patches = [mock.patch.object(g, "set_case_folding", lambda cwd: None),
                           mock.patch.object(shell_check, "CASE_INSENSITIVE", folds)]
                self.assertEqual(self.main(payload, patches)[0], expected)

    def test_every_edit_case(self):
        # EDIT_CASES, also used by the corpus diff. A credential file_path is not a NotebookEdit:
        # Edit and Write of .env pass, as on the base (writing a .env from a template is normal
        # work).
        for name, payload, expected in EDIT_CASES:
            with self.subTest(name=name):
                self.assertEqual(self.edit(payload)[0], expected)


# --- corpus diff against the base guard --------------------------------------------------------
RANK = {"allow": 0, "ask": 1, "block": 2}
BASE_VAR = "DEV_HARNESS_BASE_SCRIPTS"


def decisions(scripts, root):
    """{key: decision} of the guard in scripts (a hooks/scripts folder) for every corpus row in
    every corpus setup, bash_cases(), and EDIT_CASES. Run in a process of its own (see
    __main__): the base and this tree have modules of the same names."""
    import importlib
    import test_guard_corpus as corpus
    for name in GUARD_MODULES:  # this file imported the tree's own copies at the top
        sys.modules.pop(name, None)
    sys.path.insert(0, os.path.abspath(scripts))
    guard = importlib.import_module("guard")  # the copy in scripts
    rules = importlib.import_module("bash_rules")
    if os.path.dirname(os.path.abspath(guard.__file__)) != os.path.abspath(scripts):
        raise RuntimeError(f"imported {guard.__file__}, not the guard in {scripts}")
    out, dirs = {}, {}
    for setup in corpus.SETUPS:  # as test_guard_corpus.CorpusTests.setUpClass
        d = os.path.join(root, setup)
        os.makedirs(os.path.join(d, ".claude"))
        os.makedirs(os.path.join(d, "App.xcodeproj"))
        open(os.path.join(d, "gradlew"), "w").close()
        if setup != "none":
            with open(os.path.join(d, ".claude", "harness.json"), "w") as f:
                json.dump({"pushPolicy": setup,
                           "protectedConfigs": ["scripts/verify_thresholds.py"]}, f)
        if setup == "allow":
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "t"]):
                subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c",
                                "user.email=t@example.invalid", *args],
                               check=True, capture_output=True, env=corpus.GIT_ENV, timeout=20)
        dirs[setup] = d
    commands = [cmd for _, _, darwin, cmd in corpus.load_corpus()
                if not (darwin and sys.platform != "darwin")]
    commands += [cmd for cmd, _ in bash_cases()]
    with mock.patch.object(rules, "other_build_running", return_value=True):
        for setup, d in dirs.items():
            cfg = guard.load_config(d)
            for cmd in dict.fromkeys(commands):
                stdout = io.StringIO()
                decision = "allow"
                try:
                    with contextlib.redirect_stdout(stdout), \
                            contextlib.redirect_stderr(io.StringIO()):
                        guard.guard_bash({"tool_input": {"command": cmd}, "cwd": d}, cfg)
                except SystemExit as e:
                    decision = ("block" if e.code == 2 else
                                "ask" if '"ask"' in stdout.getvalue() else "allow")
                out[f"bash\0{setup}\0{cmd}"] = decision
    markers = os.path.join(root, "markers")
    os.makedirs(markers)
    for setup in ("none", "ask"):
        for name, payload, _ in EDIT_CASES:
            got = run_guard("edit", dict(payload, cwd=dirs[setup]), markers, scripts)[0]
            out[f"edit\0{setup}\0{name}"] = got
    return out


@unittest.skipUnless(os.environ.get(BASE_VAR), f"set {BASE_VAR} to the base's hooks/scripts")
class BaseCorpusDiffTests(unittest.TestCase):
    """No decision looser than the base: every guard corpus row in its four setups, the CH-56
    Bash cases, and the edit-mode cases (a NotebookEdit on the base never reached the guard,
    so its base decision is allow; running the base guard's edit mode on one gives allow too)."""

    def collect(self, scripts, root):
        proc = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "decisions",
                               scripts, root], capture_output=True, text=True, timeout=1200,
                              env={k: v for k, v in os.environ.items()
                                   if k != "CLAUDE_PROJECT_DIR"})
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        return json.loads(proc.stdout)

    def test_no_decision_looser_than_the_base(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        # Not "head": on a case-insensitive file system a folder named so is a `HEAD` to
        # bash_rules.no_repository, and every git commit row would ask.
        base = self.collect(os.environ[BASE_VAR], os.path.join(tmp, "base-tree"))
        head = self.collect(os.path.abspath(SCRIPTS), os.path.join(tmp, "this-tree"))
        self.assertEqual(set(base), set(head))
        looser = sorted(k for k in head if RANK[head[k]] < RANK[base[k]])
        stricter = sorted(k for k in head if RANK[head[k]] > RANK[base[k]])
        self.assertEqual(looser, [], "looser than the base")
        self.assertIn("bash\0none\0egrep TOKEN .env", stricter)
        self.assertIn("edit\0none\0notebook .env", stricter)
        print(f"[ch56 corpus diff] {len(head)} decisions; {len(stricter)} stricter, "
              f"{len(looser)} looser, {len(head) - len(stricter)} unchanged", file=sys.stderr)
        for key in stricter:
            kind, setup, what = key.split("\0")
            print(f"  stricter {kind} {setup}: {base[key]} -> {head[key]}: {what[:100]!r}",
                  file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "decisions":
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        print(json.dumps(decisions(sys.argv[2], sys.argv[3])))
    else:
        unittest.main()
