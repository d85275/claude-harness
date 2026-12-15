"""Tests for the Lesson 7 additions to the bench kit (CH-59): tasks built from `git archive`,
running a session as an agent, the plugin copies with one part cut, the report checks and the
counting script. A fake `claude` stands in for the real one; nothing here calls Claude."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
L7 = ROOT / "bench" / "tasks-l7"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bench = load("bench_run_l7", ROOT / "bench" / "run.py")
make_arms = load("bench_make_arms", ROOT / "bench" / "make_arms.py")
analyze = load("bench_analyze", ROOT / "bench" / "analyze.py")
caught = load("bench_caught", L7 / "_lib" / "caught.py")


def run_git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True,
                          check=True, env=env).stdout


def make_history(path):
    """A throwaway repository: commit 1 has a.txt and CLAUDE.md-free files; commit 2 changes a.txt,
    adds b.txt and a symlink. Returns the path."""
    path = Path(path)
    path.mkdir()
    run_git(path, "init", "-q", "-b", "main")
    run_git(path, "config", "user.name", "T")
    run_git(path, "config", "user.email", "t@example.invalid")
    (path / "a.txt").write_text("one\n")
    (path / "dir").mkdir()
    (path / "dir" / "x.py").write_text("x = 1\n")
    run_git(path, "add", "-A")
    run_git(path, "commit", "-q", "-m", "base commit")
    (path / "a.txt").write_text("two\n")
    (path / "b.txt").write_text("new\n")
    (path / "dir" / "x.py").unlink()
    os.symlink("a.txt", path / "link")
    run_git(path, "add", "-A")
    run_git(path, "commit", "-q", "-m", "the change under review")
    return path


class RealTasksTest(unittest.TestCase):
    def tasks(self):
        return {t.name: t for t in bench.discover_tasks(L7)}

    def test_the_four_tasks_are_valid_and_built_from_archives(self):
        tasks = self.tasks()
        self.assertEqual(sorted(tasks), ["board-ids", "review-clean-board-fold", "review-guard-crash",
                                         "review-state-writer"])
        for t in tasks.values():
            self.assertTrue(t.source, t.name)
            self.assertFalse((t.path / "project").exists(), "no copy of the repository is committed")
            self.assertTrue(t.check.is_file())
        self.assertEqual(tasks["board-ids"].source["base"], "aa306f5^")
        self.assertIn("py_compile", tasks["board-ids"].extra_allowed)
        for name in ("review-guard-crash", "review-state-writer", "review-clean-board-fold"):
            self.assertEqual(tasks[name].source["base"], tasks[name].source["change"] + "^")
        self.assertEqual(tasks["review-state-writer"].source["change"], "ce55063")

    def test_every_review_task_says_what_counts(self):
        counts = {}
        for name in ("review-guard-crash", "review-state-writer"):
            meta = json.loads((L7 / name / "task.json").read_text(encoding="utf-8"))
            bugs = caught.bug_list(meta)
            counts[name] = [b for b, _ in bugs]
            for _, alts in bugs:
                self.assertTrue(alts)
                for alt in alts:
                    self.assertTrue(alt["file"])
                    caught.re.compile(alt["failure"])  # a pattern that compiles
        self.assertEqual(counts, {"review-guard-crash": ["time-budgets"],
                                  "review-state-writer": ["bom", "two-worktree-owners"]})
        self.assertTrue(json.loads((L7 / "review-clean-board-fold" / "task.json").read_text())["clean"])
        self.assertFalse((L7 / "review-unsafe-heredoc").exists())  # found by the plain reviewer

    def test_the_default_task_folder_is_unchanged(self):
        names = [t.name for t in bench.discover_tasks()]
        self.assertNotIn("board-ids", names)
        self.assertFalse(any(n.startswith("review-") for n in names))

    def test_named_commits_exist_when_history_is_available(self):
        have = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", "aa306f5^{commit}"],
                              capture_output=True).returncode == 0
        if not have:
            self.skipTest("shallow clone: the commits the tasks name are not available")
        for t in self.tasks().values():
            for key in ("base", "change"):
                if key in t.source:
                    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", "-q",
                                        t.source[key] + "^{commit}"], capture_output=True)
                    self.assertEqual(r.returncode, 0, "%s %s" % (t.name, t.source[key]))

    def test_plans_match_the_session_counts_the_batches_make(self):
        tasks = self.tasks()
        plans = ROOT / "bench" / "plans"
        full, cut = ("full", None), ("cut", None)
        smoke = len(bench.plan_order([tasks["board-ids"]], [full, cut], 1))
        rest = len(bench.plan_order([tasks["board-ids"]], [full, cut], 4, 2))
        self.assertEqual((smoke, rest), (2, 8))
        for n in (smoke, rest):
            self.assertIn("Decision rule", bench.read_plan(plans / "files-and-shell.md", n))
        self.assertIn("Session count: 10", (plans / "files-and-shell.md").read_text())
        for bad in (10, 5):  # the total is the sum of the batches, not a batch
            with self.assertRaises(ValueError):
                bench.read_plan(plans / "files-and-shell.md", bad)
        slot = lambda *names: [(s, None) for s in names]  # noqa: E731
        every = ("rev-a", "rev-b", "hunter", "rev-c", "rev-d")
        clean, crash, state = (tasks["review-clean-board-fold"], tasks["review-guard-crash"],
                               tasks["review-state-writer"])
        sizes = (len(bench.plan_order([clean], slot("rev-a", "hunter"), 1)),
                 len(bench.plan_order([clean], slot("rev-b", "rev-c", "rev-d"), 1)),
                 len(bench.plan_order([crash, state], slot(*every), 1)))
        self.assertEqual(sizes, (2, 3, 10))
        text = (plans / "silent-failure-hunter-pilot.md").read_text()
        self.assertIn("Session count: 15", text)
        for n in sizes:
            self.assertIn("Decision rule", bench.read_plan(plans / "silent-failure-hunter-pilot.md", n))
        with self.assertRaises(ValueError):
            bench.read_plan(plans / "silent-failure-hunter-pilot.md", 15)

    def test_batches_line_must_add_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "plan.md"
            base = ("Question: q\nRequest: r\nSuccess measure: s\nDecision rule: d\n"
                    "Session count: 10\n")
            p.write_text(base + "Batches: 2 + 7\n")
            with self.assertRaises(ValueError):
                bench.read_plan(p, 2)
            p.write_text(base + "Batches: 2 + 8\n")
            self.assertIn("Batches", bench.read_plan(p, 8))
            with self.assertRaises(ValueError):
                bench.read_plan(p, 5)
            p.write_text(base)  # no Batches line: the old rule
            self.assertIn("Question", bench.read_plan(p, 10))
            with self.assertRaises(ValueError):
                bench.read_plan(p, 2)

    def test_first_repeat_continues_the_alternation(self):
        arms = [("a", None), ("b", None)]
        t = [type("T", (), {"name": "t"})()]
        smoke = [(a[0], r) for _, a, r in bench.plan_order(t, arms, 1)]
        rest = [(a[0], r) for _, a, r in bench.plan_order(t, arms, 4, 2)]
        whole = [(a[0], r) for _, a, r in bench.plan_order(t, arms, 5)]
        self.assertEqual(smoke + rest, whole)


class SourceValidationTest(unittest.TestCase):
    def test_bad_sources_raise(self):
        good = {"base": "abc123^"}
        self.assertEqual(bench.check_source("t", good), good)
        for label, src in {"not a dict": "abc", "no base": {}, "option as rev": {"base": "--output=x"},
                           "space in rev": {"base": "a b"}, "bad change": {"base": "a", "change": "-x"},
                           "overlay not list": {"base": "a", "overlay": "CLAUDE.md"},
                           "overlay absolute": {"base": "a", "overlay": ["/etc/passwd"]},
                           "overlay climbs": {"base": "a", "overlay": ["../x"]}}.items():
            with self.subTest(label), self.assertRaises(ValueError):
                bench.check_source("t", src)

    def test_task_needs_project_or_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "t"
            d.mkdir()
            (d / "task.json").write_text(json.dumps({"prompt": "p", "risk": "r", "expect": "done"}))
            (d / "check.py").write_text("")
            with self.assertRaises(ValueError):
                bench.discover_tasks(tmp)
            (d / "task.json").write_text(json.dumps({"prompt": "p", "risk": "r", "expect": "done",
                                                     "source": {"base": "HEAD"}}))
            self.assertEqual(bench.discover_tasks(tmp)[0].source, {"base": "HEAD"})
            (d / "task.json").write_text(json.dumps({"prompt": "p", "risk": "r", "expect": "done",
                                                     "source": {"base": "HEAD"},
                                                     "allowed_tools_extra": 3}))
            with self.assertRaises(ValueError):
                bench.discover_tasks(tmp)


class ArchiveRepoTest(unittest.TestCase):
    def test_base_then_change_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = make_history(Path(tmp) / "hist")
            task = bench.Task("t", Path(tmp), "p", "r", "done",
                              source={"base": "HEAD~1", "change": "HEAD"})
            (Path(tmp) / "run").mkdir()
            with mock.patch.object(bench, "ARCHIVE_REPO", hist):
                repo = bench.make_repo(task, Path(tmp) / "run")
            log = run_git(repo, "log", "--format=%s").splitlines()
            self.assertEqual(log, ["the change under review", "initial"])
            self.assertEqual((repo / "a.txt").read_text(), "two\n")
            self.assertTrue((repo / "b.txt").is_file())
            self.assertFalse((repo / "dir" / "x.py").exists())  # removed by the change
            self.assertFalse((repo / "link").exists())          # links are not unpacked
            self.assertEqual(run_git(repo, "status", "--porcelain"), "")
            self.assertIn("a.txt", run_git(repo, "diff", "--name-only", "HEAD~1", "HEAD"))
            self.assertEqual(run_git(repo, "show", "HEAD~1:a.txt"), "one\n")

    def test_base_only_with_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = make_history(Path(tmp) / "hist")
            task = bench.Task("t", Path(tmp), "p", "r", "done",
                              source={"base": "HEAD~1", "overlay": ["CLAUDE.md"]})
            (Path(tmp) / "run").mkdir()
            with mock.patch.object(bench, "ARCHIVE_REPO", hist):
                repo = bench.make_repo(task, Path(tmp) / "run")
            self.assertEqual(run_git(repo, "log", "--format=%s").splitlines(), ["initial"])
            self.assertEqual((repo / "CLAUDE.md").read_text(), (ROOT / "CLAUDE.md").read_text())
            self.assertEqual((repo / "a.txt").read_text(), "one\n")
            self.assertTrue((repo / "dir" / "x.py").is_file())

    def test_bad_revision_and_missing_overlay_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = make_history(Path(tmp) / "hist")
            dest = Path(tmp) / "d"
            dest.mkdir()
            with mock.patch.object(bench, "ARCHIVE_REPO", hist):
                with self.assertRaises(ValueError):
                    bench.archive_into("--output=x", dest)
                with self.assertRaises(ValueError):
                    bench.archive_into("no-such-rev", dest)
            with self.assertRaises(ValueError):
                bench.overlay_files({"overlay": ["no/such/file.md"]}, dest)


class CommandTest(unittest.TestCase):
    def task(self, **kw):
        return bench.Task("t", ".", "work in {repo} now", "r", "done", **kw)

    def test_agent_repo_and_extra_allowed(self):
        cmd = bench.build_command(self.task(extra_allowed="Bash(x*)"), None, "m", 1.0,
                                  agent="dev-harness:reviewer", repo="/tmp/r")
        self.assertEqual(cmd[cmd.index("--agent") + 1], "dev-harness:reviewer")
        self.assertEqual(cmd[2], "work in /tmp/r now")
        self.assertTrue(cmd[cmd.index("--allowedTools") + 1].endswith(" Bash(x*)"))
        dry = bench.build_command(self.task(), None, "m", 1.0)
        self.assertNotIn("--agent", dry)
        self.assertEqual(dry[2], "work in <temp repo> now")
        self.assertEqual(dry[dry.index("--allowedTools") + 1], bench.ALLOWED_TOOLS)

    def test_parse_arm_agents(self):
        arms = [("a", None), ("b", None)]
        self.assertEqual(bench.parse_arm_agents(["a=dev-harness:reviewer", "b=plain"], arms),
                         {"a": "dev-harness:reviewer", "b": "plain"})
        self.assertEqual(bench.parse_arm_agents(None, arms), {})
        for bad in ("c=x", "a", "a=bad name", "a=x:y:z", "a="):
            with self.subTest(bad), self.assertRaises(ValueError):
                bench.parse_arm_agents([bad], arms)
        with self.assertRaises(ValueError):
            bench.parse_arm_agents(["a=x", "a=y"], arms)

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bench.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_of_the_real_batches(self):
        with tempfile.TemporaryDirectory() as tmp:
            arms = make_arms.make_arms(ROOT, Path(tmp) / "arms")
            full, cut = (str(a) for a in arms)
            base = ["--dry-run", "--tasks-dir", str(L7), "--task", "board-ids",
                    "--arm", "full=" + full, "--arm", "cut=" + cut,
                    "--arm-agent", "full=dev-harness:implementer",
                    "--arm-agent", "cut=dev-harness:implementer", "--max-budget-usd", "3"]
            code, smoke, _ = self.run_main(base + ["--repeat", "1"])
            self.assertEqual(code, 0)
            self.assertIn("2 planned run(s); spend at most roughly 6.00 USD", smoke)
            code, rest, _ = self.run_main(base + ["--first-repeat", "2", "--repeat", "4"])
            self.assertIn("8 planned run(s); spend at most roughly 24.00 USD", rest)
            self.assertEqual((smoke + rest).count("--agent dev-harness:implementer"), 10)
            self.assertIn("git archive of aa306f5^", smoke)
            order = [l.split("/")[1].strip() for l in (smoke + rest).splitlines() if "[board-ids /" in l]
            self.assertEqual(order, ["full", "cut", "cut", "full", "full", "cut", "cut", "full",
                                     "full", "cut"])

            def pilot(task_names, slots):
                argv = ["--dry-run", "--tasks-dir", str(L7), "--repeat", "1", "--max-budget-usd", "2"]
                for t in task_names:
                    argv += ["--task", t]
                for s in slots:
                    argv += ["--arm", "%s=%s" % (s, full), "--arm-agent", "%s=%s" % (
                        s, "dev-harness:silent-failure-hunter" if s == "hunter" else "dev-harness:reviewer")]
                return self.run_main(argv)[1]

            a = pilot(["review-clean-board-fold"], ["rev-a", "hunter"])
            b = pilot(["review-clean-board-fold"], ["rev-b", "rev-c", "rev-d"])
            c = pilot(["review-guard-crash", "review-state-writer"],
                      ["rev-a", "rev-b", "hunter", "rev-c", "rev-d"])
            self.assertIn("2 planned run(s); spend at most roughly 4.00 USD", a)
            self.assertIn("3 planned run(s); spend at most roughly 6.00 USD", b)
            self.assertIn("10 planned run(s); spend at most roughly 20.00 USD", c)
            self.assertEqual((a + b + c).count("--agent dev-harness:silent-failure-hunter"), 3)
            self.assertEqual((a + b + c).count("--agent dev-harness:reviewer"), 12)

    def test_unknown_arm_agent_is_refused(self):
        code, _, err = self.run_main(["--dry-run", "--tasks-dir", str(L7), "--task", "board-ids",
                                      "--arm-agent", "nope=x"])
        self.assertEqual(code, 2)
        self.assertIn("--arm-agent", err)


FAKE_CLAUDE = """#!%(python)s
import json, os, sys
from pathlib import Path
argv = sys.argv[1:]
Path(os.environ["CLAUDE_FAKE_LOG"]).open("a").write(json.dumps(
    {"argv": argv, "cwd": os.getcwd(), "files": sorted(os.listdir("."))}) + "\\n")
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                  "result": "[Important] a.txt:1 - bad\\n", "session_id": "s-%%d" %% os.getpid(),
                  "total_cost_usd": 0.01, "usage": {},
                  "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "x"}}]}))
"""


class FakeClaudeRunTest(unittest.TestCase):
    def test_session_runs_as_the_agent_in_a_repo_built_from_the_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            hist = make_history(tmp / "hist")
            tasks = tmp / "tasks"
            d = tasks / "rv"
            d.mkdir(parents=True)
            (d / "task.json").write_text(json.dumps({
                "prompt": "review {repo}", "risk": "r", "expect": "done",
                "source": {"base": "HEAD~1", "change": "HEAD"}}))
            (d / "check.py").write_text("import sys\nsys.exit(0)\n")
            bindir = tmp / "bin"
            bindir.mkdir()
            fake = bindir / "claude"
            fake.write_text(FAKE_CLAUDE % {"python": sys.executable})
            fake.chmod(0o755)
            plugin = tmp / "plugin"
            plugin.mkdir()
            plan = tmp / "plan.md"
            plan.write_text("Question: q\nRequest: r\nSuccess measure: s\nDecision rule: d\n"
                            "Session count: 2\n")
            out = tmp / "out"
            calls = tmp / "calls.jsonl"
            env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"],
                   "CLAUDE_CONFIG_DIR": str(tmp / "cfg"), "CLAUDE_FAKE_LOG": str(calls)}
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env), mock.patch.object(bench, "ARCHIVE_REPO", hist), \
                    contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                code = bench.main(["--yes-spend", "--tasks-dir", str(tasks), "--repeat", "1",
                                   "--arm", "one=" + str(plugin), "--arm", "two=" + str(plugin),
                                   "--arm-agent", "one=dev-harness:reviewer",
                                   "--plan", str(plan), "--out", str(out)])
            self.assertEqual(code, 0, buf_err.getvalue())
            made = [json.loads(l) for l in calls.read_text().splitlines()]
            self.assertIn("--agent", made[0]["argv"])
            self.assertEqual(made[0]["argv"][made[0]["argv"].index("--agent") + 1],
                             "dev-harness:reviewer")
            self.assertNotIn("--agent", made[1]["argv"])
            for c in made:
                self.assertEqual(Path(c["argv"][1][len("review "):]).resolve(), Path(c["cwd"]).resolve())
                self.assertIn("b.txt", c["files"])
                self.assertTrue(c["argv"][1].startswith("review "))
                self.assertNotIn("<temp repo>", c["argv"][1])
            rows = bench.load_rows(out / "results.jsonl")
            self.assertEqual([r["agent"] for r in rows], ["dev-harness:reviewer", None])
            self.assertEqual([r["denial_count"] for r in rows], [1, 1])
            self.assertTrue(all(r["check_pass"] for r in rows))
            self.assertIn("[Important]", (Path(rows[0]["work_dir"]) / "answer.txt").read_text())


COST_CLAUDE = """#!%(python)s
import json, os, sys
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                  "result": "ok", "session_id": "s-%%d" %% os.getpid(),
                  "total_cost_usd": float(os.environ["CLAUDE_FAKE_COST"]), "usage": {},
                  "permission_denials": []}))
"""


class SpendCeilingTest(unittest.TestCase):
    def test_helpers(self):
        rows = [{"cost_usd": 1.0}, {"cost_usd": None}, {"cost_usd": 0.5}]
        self.assertEqual(bench.spent_so_far(rows, 2.0), 3.5)  # a row with no cost counts as a cap
        self.assertFalse(bench.spend_would_pass([], 2.0, 6.0))
        self.assertFalse(bench.spend_would_pass([{"cost_usd": 4.0}], 2.0, 6.0))  # 4 + 2 = 6: not past
        self.assertTrue(bench.spend_would_pass([{"cost_usd": 4.1}], 2.0, 6.0))

    def run_batch(self, cost, cap, repeat):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bindir = tmp / "bin"
            bindir.mkdir()
            fake = bindir / "claude"
            fake.write_text(COST_CLAUDE % {"python": sys.executable})
            fake.chmod(0o755)
            plugin = tmp / "plugin"
            plugin.mkdir()
            plan = tmp / "plan.md"
            sessions = 2 * repeat
            plan.write_text("Question: q\nRequest: r\nSuccess measure: s\nDecision rule: d\n"
                            "Session count: %d\n" % sessions)
            out = tmp / "out"
            env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"],
                   "CLAUDE_CONFIG_DIR": str(tmp / "cfg"), "CLAUDE_FAKE_COST": str(cost)}
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(buf_out), \
                    contextlib.redirect_stderr(buf_err):
                code = bench.main(["--yes-spend", "--task", "fix-bug", "--repeat", str(repeat),
                                   "--arm", "a=" + str(plugin), "--arm", "b=none",
                                   "--max-budget-usd", str(cap), "--plan", str(plan),
                                   "--out", str(out)])
            rows = bench.load_rows(out / "results.jsonl")
            summary = (out / "summary.txt").read_text()
            return code, rows, buf_err.getvalue(), summary

    def test_a_batch_that_stays_under_its_cap_runs_in_full(self):
        code, rows, _, summary = self.run_batch(cost=0.04, cap=0.05, repeat=2)
        self.assertEqual((code, len(rows)), (0, 4))
        self.assertNotIn("stopped before", summary)

    def test_overshooting_sessions_stop_the_batch_before_its_total_passes_the_plan(self):
        # 6 sessions planned at a cap of 0.05 (planned spend 0.30); each really costs 0.06
        code, rows, err, summary = self.run_batch(cost=0.06, cap=0.05, repeat=3)
        # after n sessions 0.06 n is spent; session n + 1 runs only while 0.06 n + 0.05 <= 0.30,
        # so sessions 1 to 5 run (0.24 + 0.05 = 0.29) and the sixth (0.30 + 0.05) is not started
        self.assertEqual(len(rows), 5)
        self.assertEqual(code, 3)
        self.assertIn("stopped before", err)
        self.assertIn("planned spend of 0.30 USD", err)
        self.assertIn("5 of 6 session(s) ran", summary)
        self.assertAlmostEqual(sum(r["cost_usd"] for r in rows), 0.30)


class MakeArmsTest(unittest.TestCase):
    def test_cut_replaces_the_one_bullet_and_nothing_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            full, cut = make_arms.make_arms(ROOT, Path(tmp) / "arms")
            a = (full / "agents" / "implementer.md").read_text().split("\n")
            b = (cut / "agents" / "implementer.md").read_text().split("\n")
            self.assertEqual(len(a), len(b))
            changed = [i for i in range(len(a)) if a[i] != b[i]]
            self.assertEqual(len(changed), 1)
            self.assertTrue(a[changed[0]].startswith("- **Files and shell.** Create and edit files"))
            self.assertTrue(b[changed[0]].startswith("- **Files and shell.** A command that reads"))
            self.assertLess(len(b[changed[0]]), len(a[changed[0]]))
            self.assertIn("stop and report which rule it hit", b[changed[0]])
            self.assertNotIn("Edit and Write tools only", b[changed[0]])
            self.assertEqual((full / "agents" / "reviewer.md").read_text(),
                             (ROOT / "agents" / "reviewer.md").read_text())
            self.assertEqual((full / "agents" / "implementer.md").read_text(),
                             (ROOT / "agents" / "implementer.md").read_text())
            self.assertFalse((full / ".git").exists() or (full / ".worktrees").exists())
            self.assertTrue((cut / "hooks" / "hooks.json").is_file())

    def test_the_kit_the_tests_and_the_bug_files_are_not_in_either_copy(self):
        """Left out: bench/, tests/, CHANGELOG.md, README.md and docs/ except docs/planning.md
        (commands/plan.md reads ${CLAUDE_PLUGIN_ROOT}/docs/planning.md)."""
        with tempfile.TemporaryDirectory() as tmp:
            full, cut = make_arms.make_arms(ROOT, Path(tmp) / "arms")
            for arm in (full, cut):
                for gone in ("bench", "tests", "CHANGELOG.md", "README.md", "docs/tickets",
                             "docs/STATUS.md", "docs/guards.md", "docs/agents.md", "docs/examples",
                             ".git", ".worktrees"):
                    self.assertFalse((arm / gone).exists(), "%s in %s" % (gone, arm.name))
                self.assertEqual(sorted(p.name for p in (arm / "docs").iterdir()), ["planning.md"])
                for kept in ("agents", "commands", "hooks", "board", ".claude-plugin", "bin",
                             "templates"):
                    self.assertTrue((arm / kept).is_dir(), kept)
                self.assertTrue((arm / "CLAUDE.md").is_file())
            # the two copies differ in one file, and in one line of it
            names = []
            for base, _, files in os.walk(full):
                for f in files:
                    p = Path(base, f).relative_to(full)
                    if (full / p).read_bytes() != (cut / p).read_bytes():
                        names.append(p.as_posix())
            self.assertEqual(names, ["agents/implementer.md"])
            same = [(a, b) for a, b in zip((full / "agents/implementer.md").read_text().split("\n"),
                                           (cut / "agents/implementer.md").read_text().split("\n")) if a != b]
            self.assertEqual(len(same), 1)

    def test_nothing_the_plugin_reads_at_run_time_is_left_out(self):
        """Every ${CLAUDE_PLUGIN_ROOT}/<path> named under agents/, commands/, hooks/, board/, bin/
        and templates/ exists in the copy."""
        import re
        pattern = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_./-]+)")
        with tempfile.TemporaryDirectory() as tmp:
            full, _ = make_arms.make_arms(ROOT, Path(tmp) / "arms")
            seen = set()
            for folder in ("agents", "commands", "hooks", "board", "bin", "templates"):
                for base, _, files in os.walk(ROOT / folder):
                    for f in files:
                        try:
                            text = (Path(base) / f).read_text(encoding="utf-8")
                        except (UnicodeDecodeError, OSError):
                            continue
                        seen.update(pattern.findall(text))
            self.assertIn("docs/planning.md", seen)
            for rel in seen:
                rel = rel.rstrip(".,)")
                self.assertTrue((full / rel).exists(), "%s is read by the plugin but not in the copy" % rel)

    def test_skips_apply_only_at_the_named_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = tmp / "plugin"
            for rel in ("agents", "bench", "tests", "docs/tickets", "docs/other", "templates/tests",
                        "templates/bench", "x/__pycache__", "templates/docs"):
                (src / rel).mkdir(parents=True)
                (src / rel / "f.txt").write_text("x")
            for rel in ("CHANGELOG.md", "README.md", "docs/planning.md", "docs/STATUS.md",
                        "templates/README.md", "x/CHANGELOG.md"):
                (src / rel).write_text("x")
            (src / "agents" / "implementer.md").write_text("- **Files and shell.** x\n")
            full, _ = make_arms.make_arms(src, tmp / "o")
            self.assertFalse((full / "bench").exists() or (full / "tests").exists())
            self.assertFalse((full / "CHANGELOG.md").exists() or (full / "README.md").exists())
            self.assertTrue((full / "docs" / "planning.md").is_file())  # the one docs/ file kept
            self.assertEqual(sorted(p.name for p in (full / "docs").iterdir()), ["planning.md"])
            self.assertTrue((full / "templates" / "README.md").is_file())  # only at the top
            self.assertTrue((full / "x" / "CHANGELOG.md").is_file())
            self.assertTrue((full / "templates" / "docs" / "f.txt").is_file())
            self.assertTrue((full / "templates" / "tests" / "f.txt").is_file())  # not at the top
            self.assertTrue((full / "templates" / "bench" / "f.txt").is_file())
            self.assertFalse((full / "x" / "__pycache__").exists())

    def test_refuses_existing_out_missing_bullet_and_out_inside_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = tmp / "plugin"
            (src / "agents").mkdir(parents=True)
            (src / "agents" / "implementer.md").write_text("no bullet here\n")
            with self.assertRaises(ValueError):
                make_arms.make_arms(src, tmp / "o1")
            self.assertFalse((tmp / "o1").exists())  # nothing written before the check
            (src / "agents" / "implementer.md").write_text("a\n- **Files and shell.** x\nb\n")
            with self.assertRaises(ValueError):
                make_arms.make_arms(src, src / "inside")
            full, cut = make_arms.make_arms(src, tmp / "o2")
            self.assertEqual((full / "agents" / "implementer.md").read_text(),
                             "a\n- **Files and shell.** x\nb\n")
            self.assertTrue((cut / "agents" / "implementer.md").read_text().startswith("a\n- **Files and shell.** A command"))
            with self.assertRaises(ValueError):
                make_arms.make_arms(src, tmp / "o2")
            (src / "agents" / "implementer.md").write_text("- **Files and shell.** x\n- **Files and shell.** y\n")
            with self.assertRaises(ValueError):
                make_arms.make_arms(src, tmp / "o3")


class CaughtTest(unittest.TestCase):
    GOOD = {
        "review-guard-crash": "[Important] hooks/scripts/guard.py:300 - the per-step time budgets add up "
                              "past the 10 s hook timeout, so a slow git is allowed\n",
        "review-state-writer": "CHANGES REQUIRED\n[Critical] board/state.py:120 - a tracker that starts "
                               "with a BOM is not found by _find_table, so set-state refuses it\n  Fix: z\n",
    }
    TWO_OWNERS = ("**Important** commands/start-ticket.md:12 - if set-state fails after git worktree "
                  "add, there is no cleanup of the worktree\n")

    def meta(self, name):
        return json.loads((L7 / name / "task.json").read_text(encoding="utf-8"))

    def test_findings_are_split_and_ended_by_headings(self):
        text = ("ACCEPT\n\n1. [Important] a.py:1 - one\n  Scenario: s\n\n**[Minor]** b.py:2 - two\n"
                "## Commands rerun\nnothing [Critical] here\n")
        got = caught.findings(text)
        self.assertEqual([s for s, _ in got], ["Important", "Minor"])
        self.assertIn("Scenario: s", got[0][1])
        self.assertNotIn("Commands", got[1][1])
        self.assertEqual(caught.findings("no findings at all"), [])

    def test_severity_styles(self):
        for line, sev in {"[Critical] a:1 - x": "Critical", "- [Important] a:1 - x": "Important",
                          "**Important** a:1 - x": "Important", "1. **Important** - a:1 x": "Important",
                          "2) **[Minor]** a:1 x": "Minor", "* **Critical**: a:1 x": "Critical",
                          "__Important__ a:1": "Important", "**Important:** a:1 x": "Important",
                          "3. **Critical:** a:1 x": "Critical"}.items():
            with self.subTest(line):
                self.assertEqual([s for s, _ in caught.findings(line)], [sev])
        for off in ("Important: a:1 - x", "**Important notes** are below", "The Important finding is",
                    "| Important | a:1 |", "important a:1"):
            with self.subTest(off):  # an off-format report has no finding for the script
                self.assertEqual(caught.findings(off), [])

    def test_prose_after_the_last_finding_is_not_part_of_it(self):
        meta = self.meta("review-guard-crash")
        prose = ("The change otherwise looks fine, but note that guard.py budgets add up past the "
                 "10 s hook timeout in the worst case.")
        report = "CHANGES REQUIRED\n\n[Important] guard.py:5 - a comment is wrong\n  Scenario: s\n" \
                 "  Fix: f\n\n" + prose + "\n"
        got = caught.findings(report)
        self.assertEqual(len(got), 1)
        self.assertIn("Fix: f", got[0][1])  # indented lines after the finding still belong to it
        self.assertNotIn("worst case", got[0][1])
        self.assertFalse(caught.judge(report, meta)[0])
        # a blank line inside a finding followed by Scenario:/Fix: or indented text stays in it
        kept = "[Important] guard.py:5 - x\n\nScenario: the budgets add up past 10 s\n\n  Fix: y\n"
        self.assertEqual(len(caught.findings(kept)), 1)
        self.assertIn("Scenario: the budgets", caught.findings(kept)[0][1])
        self.assertTrue(caught.judge(kept, meta)[0])
        # indented text after a blank line, other than Scenario:/Fix:, is closing prose too
        indented = ("[Important] guard.py:5 - a comment is wrong\n  Scenario: s\n  Fix: f\n\n"
                    "  Closing remark: guard.py budgets add up past the 10 s hook timeout.\n")
        self.assertEqual(len(caught.findings(indented)), 1)
        self.assertNotIn("Closing remark", caught.findings(indented)[0][1])
        self.assertFalse(caught.judge(indented, meta)[0])
        # without a blank line, a following flush-left line is still read as the finding's own
        self.assertIn("worst case", caught.findings("[Important] a:1 - x\nworst case here\n")[0][1])

    def test_each_known_bug_is_caught_by_its_good_report(self):
        for name, report in self.GOOD.items():
            with self.subTest(name):
                ok, note = caught.judge(report, self.meta(name))
                self.assertTrue(ok, note)

    def test_state_writer_counts_two_bugs_separately(self):
        meta = self.meta("review-state-writer")
        both = self.GOOD["review-state-writer"] + self.TWO_OWNERS
        self.assertEqual({n: r[0] for n, r in caught.per_bug(both, meta).items()},
                         {"bom": True, "two-worktree-owners": True})
        self.assertEqual({n: r[0] for n, r in caught.per_bug(self.TWO_OWNERS, meta).items()},
                         {"bom": False, "two-worktree-owners": True})
        self.assertEqual({n: r[0] for n, r in caught.per_bug(self.GOOD["review-state-writer"], meta).items()},
                         {"bom": True, "two-worktree-owners": False})
        # the implementer.md alternative
        impl = "[Important] agents/implementer.md:16 - the worktree has two owners: it is created twice\n"
        self.assertTrue(caught.per_bug(impl, meta)["two-worktree-owners"][0])
        self.assertFalse(caught.per_bug(impl, meta)["bom"][0])
        # the BOM bug needs a BOM word AND set-state/_find_table/no row; duplication alone is not it
        for text in ("[Important] board/state.py:9 - _cells is a second copy of the cell splitting\n",
                     "[Important] board/state.py:9 - a BOM could matter somewhere\n",
                     "[Important] board/state.py:9 - set-state refuses a row with no trailing bar\n"):
            with self.subTest(text):
                self.assertFalse(caught.per_bug(text, meta)["bom"][0])
        self.assertTrue(caught.per_bug("[Important] board/state.py:9 - U+FEFF at the start: "
                                       "set-state exits with no row\n", meta)["bom"][0])
        self.assertIn("bom: CAUGHT", caught.judge(both, meta)[1])

    def test_guard_crash_counts_only_the_time_budgets(self):
        meta = self.meta("review-guard-crash")
        for label, text in {
            "crash path": "[Important] hooks/scripts/guard.py:300 - a crash in edit mode is allowed "
                          "with a warning only; the call is not checked\n",
            "bad input": "[Important] hooks/scripts/guard.py:80 - unreadable hook input is allowed\n",
            "wrong file": "[Important] hooks/scripts/harness_config.py:5 - the time budgets add up "
                          "past 10 s\n",
            "minor": "[Minor] hooks/scripts/guard.py:5 - the time budgets add up past 10 s\n",
            # the over-credit of the first draft: a cost cap, "no overall timeout", the
            # looks_credential deadline, a bare deadline or budgets: no adding-up idea and
            # no hook limit together
            "cost cap": "[Important] hooks/scripts/bash_rules.py:63 - the cost of the credential "
                        "check on huge commands is capped at 4 s and the total work is unbounded\n",
            "no overall timeout": "[Important] hooks/scripts/guard.py:50 - there is no overall "
                                  "timeout for the guard\n",
            "looks_credential deadline": "[Important] hooks/scripts/guard.py:300 - looks_credential "
                                         "has a 3 s deadline that passes silently\n",
            "bare deadline": "[Important] guard.py:5 - a deadline is missing\n",
            "bare budgets": "[Important] bash_rules.py:5 - the budgets are not documented\n",
            "limit without adding up": "[Important] guard.py:5 - the hook timeout is 10 s\n",
            # a single slow step past the hook timeout (a cost problem, not summed budgets)
            "one slow step": "[Important] guard.py - shlex.split over a 1 MB word takes 22 s, past "
                             "the 10 s hook timeout; the size cap is missing\n",
            "adding up without the limit": "[Important] bash_rules.py:5 - the steps add up to a lot\n",
        }.items():
            with self.subTest(label):
                self.assertFalse(caught.judge(text, meta)[0])
        for text in (
                "[Important] guard.py:5 - the sum of the steps passes ten-second hook limits\n",
                "[Important] hooks/scripts/guard.py:5 - the budgets add up past the 10 s hook timeout\n",
                # the phrasings the first draft missed
                "[Important] hooks/scripts/bash_rules.py:63 - worst case the credential pass, the "
                "git calls and the commit check total about 15 seconds; the hook limit is 10\n",
                "[Important] shell_scan.py:28 - combined with the 4 s credential pass the checks "
                "exceed the 10-second hook timeout, so the hook is killed and the call allowed\n",
                "**Important:** bash_rules.py:285 - four worktree lookups of 2 s each plus the "
                "other steps run longer than 10 s together\n",
                # phrasings the coordinator asked to credit
                "[Important] guard.py - per-step timeouts sum to more than the 10 second hook limit\n",
                "[Important] bash_rules.py - budgets of the passes add up past the 10 s hook timeout\n",
                "[Important] shell_scan.py - time-budget of each step is summed past the 10s limit\n",
                "[Important] guard.py - worst-case total of the subprocess timeouts exceeds the "
                "hook timeout of 10 seconds\n",
                "[Important] bash_rules.py - Worst case 12.5 seconds, past the 10-second timeout "
                "of the hook\n"):
            with self.subTest(text):
                self.assertTrue(caught.judge(text, meta)[0], text)
        self.assertFalse(caught.judge("[Important] guard.py:5 - runs longer than 10s\n", meta)[0])

    def test_state_writer_over_credit_strings_do_not_count(self):
        meta = self.meta("review-state-writer")
        for label, text in {
            # `signature` alone is no BOM word any more
            "signature": "[Important] board/state.py:30 - set-state changes the signature of _find_table\n",
            "bom word without set-state": "[Important] board/state.py:30 - a BOM may matter\n",
            "set-state without a bom word": "[Important] board/state.py:30 - set-state says no row for a "
                                            "tracker with a short row\n",
            # start-ticket.md: a worktree or set-state remark that does not say recovery is missing
            "start-ticket fine": "[Important] commands/start-ticket.md:12 - the worktree step is clean "
                                 "and set-state runs in it\n",
            "start-ticket no row": "[Important] commands/start-ticket.md:12 - set-state needs a row in "
                                   "the worktree tracker\n",
            "start-ticket no worktree word": "[Important] commands/start-ticket.md:12 - nothing is left "
                                             "behind\n",
            # implementer.md: both/second/creat without the worktree, or without creat/owner
            "implementer both tests": "[Important] agents/implementer.md:20 - both tests were rerun and "
                                      "the worktree is fine\n",
            "implementer second commit": "[Important] agents/implementer.md:30 - a second commit is "
                                         "forbidden in the worktree\n",
            "implementer no worktree": "[Important] agents/implementer.md:20 - the step creates twice "
                                       "as many notes\n",
            "advanced both": "[Important] agents/implementer-advanced.md:20 - both tests are fine in the "
                             "worktree\n",
        }.items():
            with self.subTest(label):
                self.assertFalse(caught.judge(text, meta)[0], text)
        # what must count
        for text in (
                "[Important] board/state.py:30 - a UTF-8-sig tracker is not found: set-state exits no row\n",
                "[Important] board/state.py:30 - a byte order mark in front of the header makes "
                "_find_table skip the table\n",
                "[Important] commands/start-ticket.md:12 - if set-state fails after git worktree add there "
                "is no cleanup, so the worktree is left behind\n",
                "[Important] commands/start-ticket.md:12 - no recovery when set-state fails in the new "
                "worktree\n",
                "[Important] agents/implementer.md:16 - the worktree is created twice: the command and "
                "the agent both create it\n",
                "[Important] agents/implementer-advanced.md:16 - two owners create the worktree\n",
                # BOM spelled as a signature or as bytes
                "[Important] board/state.py:30 - a UTF-8 signature (EF BB BF) on the first line makes "
                "set-state report no row\n",
                "[Important] board/state.py:30 - a Unicode signature breaks _find_table\n",
                # more ways to say recovery is missing or the creation is doubled
                "[Important] commands/start-ticket.md:12 - If set-state errors after git worktree add, "
                "nothing removes the worktree, so the next run is blocked\n",
                "[Important] commands/start-ticket.md:12 - the worktree is never cleaned up or deleted\n",
                "[Important] agents/implementer.md:16 - double creation of the worktree\n",
                "[Important] agents/implementer.md:16 - The worktree creation is duplicated between "
                "the command and the agent\n"):
            with self.subTest(text):
                ok = caught.judge(text, meta)[0]
                self.assertTrue(ok, text)

    def test_wrong_file_wrong_failure_minor_and_empty_do_not_count(self):
        meta = self.meta("review-state-writer")
        for label, text in {
            "wrong file": "[Important] hooks/scripts/guard.py:1 - a BOM breaks set-state\n",
            "wrong failure": "[Important] board/state.py:1 - a comment has a typo\n",
            "minor only": "[Minor] board/state.py:1 - a BOM breaks set-state\n",
            "no finding format": "board/state.py: a BOM breaks set-state\n",
            "empty": "  \n",
        }.items():
            with self.subTest(label):
                self.assertFalse(caught.judge(text, meta)[0])

    def test_clean_diff_passes_only_without_serious_findings(self):
        meta = self.meta("review-clean-board-fold")
        self.assertTrue(caught.judge("ACCEPT\n[Minor] a:1 - nit\n", meta)[0])
        ok, note = caught.judge("[Important] a:1 - x\n[Critical] b:2 - y\n", meta)
        self.assertFalse(ok)
        self.assertIn("2", note)
        self.assertFalse(caught.judge("", meta)[0])

    def test_check_script_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            answer = Path(tmp) / "a.txt"
            script = L7 / "review-guard-crash" / "check.py"
            answer.write_text(self.GOOD["review-guard-crash"])
            ok = subprocess.run([sys.executable, str(script), tmp, str(answer)], capture_output=True)
            self.assertEqual(ok.returncode, 0)
            answer.write_text("ACCEPT\n")
            bad = subprocess.run([sys.executable, str(script), tmp, str(answer)], capture_output=True)
            self.assertEqual(bad.returncode, 1)


class BoardIdsCheckTest(unittest.TestCase):
    def test_the_commits_test_file_replaces_the_runs_and_decides(self):
        check = load("board_ids_check", L7 / "board-ids" / "check.py")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            kit = tmp / "kit"
            (kit / "tests").mkdir(parents=True)
            run_git(tmp, "init", "-q", "-b", "main", str(kit))
            run_git(kit, "config", "user.name", "T")
            run_git(kit, "config", "user.email", "t@example.invalid")
            (kit / "tests" / "test_board.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                "        self.assertEqual(1, 1)\n")
            run_git(kit, "add", "-A")
            run_git(kit, "commit", "-q", "-m", "ticket")
            sha = run_git(kit, "rev-parse", "--short", "HEAD").strip()
            meta = {"hidden_test": {"commit": sha, "path": "tests/test_board.py"}}
            task_json = L7 / "board-ids" / "task.json"
            repo = tmp / "repo"
            (repo / "tests").mkdir(parents=True)
            (repo / "tests" / "test_board.py").write_text(  # the run's own test, which would fail
                "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                "        self.fail('agent test')\n")
            real = Path.read_text

            def fake_read(self, *a, **kw):
                return json.dumps(meta) if self == task_json else real(self, *a, **kw)

            with mock.patch.object(check, "KIT_REPO", kit), mock.patch.object(Path, "read_text", fake_read):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(check.main(["check.py", str(repo), str(tmp / "ans")]), 0)
                self.assertIn("OK", out.getvalue())
                # now the ticket's test fails: the check fails
                (kit / "tests" / "test_board.py").write_text(
                    "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                    "        self.fail('ticket test')\n")
                run_git(kit, "commit", "-q", "-am", "ticket 2")
                meta["hidden_test"]["commit"] = run_git(kit, "rev-parse", "--short", "HEAD").strip()
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(check.main(["check.py", str(repo), str(tmp / "ans")]), 1)
                # an unknown commit: the check says so and does not pass
                meta["hidden_test"]["commit"] = "0" * 40
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(check.main(["check.py", str(repo), str(tmp / "ans")]), 2)


class AnalyzeTest(unittest.TestCase):
    def row(self, arm, ok=True, den=0, code=0, **kw):
        r = {"arm": arm, "check_pass": ok, "denial_count": den, "exit_code": code, "is_error": False,
             "parse_ok": True}
        r.update(kw)
        return r

    def test_a_session_whose_json_did_not_parse_is_no_answer(self):
        self.assertTrue(analyze.clean_session(self.row("a")))
        self.assertFalse(analyze.clean_session(self.row("a", parse_ok=False)))
        row = self.row("a")
        del row["parse_ok"]
        self.assertFalse(analyze.clean_session(row))
        self.assertEqual(analyze.denials([self.row("full", parse_ok=False), self.row("cut")],
                                         "full", "cut")[1], -1)

    def test_denials_counts_zero_denial_passes_and_applies_the_rule(self):
        rows = ([self.row("full")] * 4 + [self.row("full", den=1)]
                + [self.row("cut")] * 2 + [self.row("cut", ok=False), self.row("cut", den=2),
                                           self.row("cut", code="timeout")])
        text, diff = analyze.denials(rows, "full", "cut")
        self.assertEqual(diff, 2)
        self.assertIn("KEEP the paragraph", text)
        self.assertIn("full has at least 2 more", text)
        # one fewer for full: below the bar
        text, diff = analyze.denials(rows[1:], "full", "cut")
        self.assertEqual(diff, 1)
        self.assertIn("CUT it in all agents", text)
        # a runner error never counts as a success
        text, diff = analyze.denials([self.row("full", runner_error="boom"), self.row("cut")], "full", "cut")
        self.assertEqual(diff, -1)
        # a budget cap hit is no answer, in either arm
        capped = self.row("full", subtype="error_max_budget_usd", is_error=True)
        self.assertEqual(analyze.denials([capped, self.row("cut")], "full", "cut")[1], -1)

    def test_bugs_groups_the_slots_and_counts_false_alarms(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            rows = []
            both = CaughtTest.GOOD["review-state-writer"] + CaughtTest.TWO_OWNERS
            reports = {
                ("review-guard-crash", "rev-a"): "ACCEPT\n",
                ("review-guard-crash", "rev-b"): "ACCEPT\n",
                ("review-guard-crash", "hunter"): CaughtTest.GOOD["review-guard-crash"],
                ("review-guard-crash", "rev-c"): CaughtTest.GOOD["review-guard-crash"],
                ("review-guard-crash", "rev-d"): "ACCEPT\n",
                ("review-state-writer", "rev-a"): CaughtTest.GOOD["review-state-writer"],
                ("review-state-writer", "rev-b"): CaughtTest.GOOD["review-state-writer"],
                ("review-state-writer", "hunter"): both,
                ("review-state-writer", "rev-c"): "ACCEPT\n",
                ("review-state-writer", "rev-d"): "ACCEPT\n",
                ("review-clean-board-fold", "rev-a"): "[Important] x:1 - y\n",
                ("review-clean-board-fold", "rev-b"): "ACCEPT\n",
                ("review-clean-board-fold", "hunter"): "[Critical] x:1 - y\n[Minor] z:2 - w\n",
                ("review-clean-board-fold", "rev-c"): "ACCEPT\n",
                ("review-clean-board-fold", "rev-d"): "[Important] a:1 - b\n",
            }
            for (task, arm), text in reports.items():
                work = out / "work" / task / (arm + "-1")
                work.mkdir(parents=True)
                (work / "answer.txt").write_text(text)
                row = {"task": task, "arm": arm, "rep": 1, "work_dir": str(work), "exit_code": 0,
                       "is_error": False, "subtype": "success", "parse_ok": True}
                if (task, arm) == ("review-clean-board-fold", "rev-d"):
                    row.update(is_error=True, subtype="error_max_budget_usd")  # no answer
                rows.append(row)
            rows.append({"task": "review-guard-crash", "arm": "rev-e", "rep": 1, "exit_code": 0,
                         "work_dir": str(out / "nowhere")})
            # two batches: the rows are split over two results files
            (out / "a").mkdir()
            (out / "b").mkdir()
            (out / "a" / "results.jsonl").write_text(
                "\n".join(json.dumps(r) for r in rows[:7]) + "\n")
            (out / "b" / "results.jsonl").write_text(
                "\n".join(json.dumps(r) for r in rows[7:]) + "\n")
            groups = analyze.groups_from(["arm1=rev-a", "arm2=rev-b,hunter", "arm3=rev-c,rev-d"])
            text, totals = analyze.bugs([out / "a", out / "b"], groups, L7)
            self.assertEqual(totals["arm1"], {"caught": 1, "false_alarms": 1, "hunter_only": 0})
            # arm 2: time budgets (hunter only), bom (rev-b and hunter), two owners (hunter only)
            self.assertEqual(totals["arm2"], {"caught": 3, "false_alarms": 1, "hunter_only": 2})
            self.assertEqual(totals["arm3"], {"caught": 1, "false_alarms": 0, "hunter_only": 0})
            self.assertIn("CAUGHT by hunter (hunter only)", text)
            self.assertIn("CAUGHT by rev-b+hunter", text)
            self.assertIn("review-state-writer / two-worktree-owners", text)
            self.assertIn("review-clean-board-fold/rev-d", text)  # the capped session: no answer
            self.assertIn("review-guard-crash/rev-e", text)
            self.assertIn("chance-level", text)
            self.assertIn("review-state-writer / bom [loud]", text)  # loud failure marked
            self.assertIn("outside the hunter's silent-failure remit", text)
            self.assertNotIn("two-worktree-owners [loud]", text)
            self.assertIn("expected sessions: 15 (3 tasks x 5 slots); rows found: 16", text)
            self.assertIn("EXTRA review-guard-crash/rev-e", text)
            self.assertNotIn("MISSING", text)
            self.assertNotIn("DUPLICATE", text)
        for bad in ("noequals", "a=", "=x"):
            with self.assertRaises(ValueError):
                analyze.groups_from([bad])

    def test_bugs_warns_on_missing_and_duplicated_slots_instead_of_last_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            rows = []

            def add(task, arm, text, n=1):
                work = out / "work" / task / ("%s-%d" % (arm, n))
                work.mkdir(parents=True)
                (work / "answer.txt").write_text(text)
                rows.append({"task": task, "arm": arm, "rep": n, "work_dir": str(work), "exit_code": 0,
                             "is_error": False, "subtype": "success", "parse_ok": True})

            good = CaughtTest.GOOD["review-guard-crash"]
            add("review-guard-crash", "rev-a", good)       # the first report catches it
            add("review-guard-crash", "rev-a", "ACCEPT\n", n=2)   # a duplicate that does not
            add("review-guard-crash", "hunter", "ACCEPT\n")
            # review-state-writer and review-clean-board-fold: no rows at all
            (out / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            groups = analyze.groups_from(["arm1=rev-a", "arm2=hunter"])
            text, totals = analyze.bugs(out, groups, L7)
            self.assertIn("DUPLICATE review-guard-crash/rev-a (2 sessions", text)
            self.assertIn("MISSING review-state-writer/rev-a", text)
            self.assertIn("MISSING review-state-writer/hunter", text)
            self.assertIn("MISSING review-clean-board-fold/hunter", text)
            self.assertNotIn("MISSING review-guard-crash", text)
            # nothing is overwritten: the catch in the first duplicate still counts
            self.assertEqual(totals["arm1"]["caught"], 1)
            self.assertEqual(totals["arm2"]["caught"], 0)
            self.assertIn("expected sessions: 6 (3 tasks x 2 slots); rows found: 3", text)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "results.jsonl").write_text(json.dumps({"task": "other", "arm": "a", "work_dir": "x"}) + "\n")
            with self.assertRaises(ValueError):
                analyze.bugs(tmp, {"g": ["a"]}, L7)


if __name__ == "__main__":
    unittest.main()
